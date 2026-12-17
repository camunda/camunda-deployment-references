#!/bin/bash
set -euo pipefail

# Asserts the four baseline throughput rates of a load-tested ECS cluster from its
# Prometheus. Called by .github/workflows/aws_ecs_single_region_fargate_load_tests.yml.
#
# The Prometheus of the load-test overlay is reachable only inside the VPC, so the
# query runs in its own container through ECS Exec (`wget` is part of the stock image).
#
# Usage:
#   prometheus-baseline-check.sh check      # reads ECS_CLUSTER, PROMETHEUS_SERVICE, PROMETHEUS_ENDPOINT,
#                                           # LOAD_TESTS_START_RATE, AWS_REGION
#   prometheus-baseline-check.sh selftest

RATE_WINDOW="2m"
TOLERANCE="0.5"
ATTEMPTS=12
RETRY_SECONDS=15

PI_METRIC="zeebe_element_instance_events_total"
JOB_METRIC="zeebe_job_events_total"

# Name, check, then PromQL, one rule per line. The check is `tolerance` (within
# TOLERANCE of the configured start rate) or `positive` (more than 0).
baseline_queries() {
    cat <<QUERIES
process_instances_created|tolerance|sum(rate(${PI_METRIC}{type="PROCESS",action="activated"}[${RATE_WINDOW}]))
process_instances_completed|positive|sum(rate(${PI_METRIC}{type="PROCESS",action="completed"}[${RATE_WINDOW}]))
jobs_created|positive|sum(rate(${JOB_METRIC}{action="created"}[${RATE_WINDOW}]))
jobs_completed|positive|sum(rate(${JOB_METRIC}{action="completed"}[${RATE_WINDOW}]))
QUERIES
}

# stdin: the output of `aws ecs execute-command`, which wraps the API answer in
# session banners. Prints the API answer.
extract_json() {
    grep -m1 '^{' || true
}

# stdin: an /api/v1/query answer. Prints the sum of the returned samples, or
# nothing when the vector is empty or the query failed.
vector_value() {
    jq -r 'if .status == "success" and (.data.result | length) > 0
        then ([.data.result[].value[1] | tonumber] | add) else empty end' 2>/dev/null || true
}

# $1: label, stdin: an /api/v1/query answer. Prints the distinct values, sorted,
# with `<none>` standing for a series that lacks the label.
distinct_label() {
    jq -r --arg l "$1" '[.data.result[]? | (.metric[$l] // "<none>")] | unique | join(", ")' 2>/dev/null || true
}

# $1: value, $2: expected, $3: relative tolerance.
within_tolerance() {
    awk -v v="$1" -v e="$2" -v t="$3" 'BEGIN { exit !(v >= e * (1 - t) && v <= e * (1 + t)) }'
}

# $1: value.
is_positive() {
    awk -v v="$1" 'BEGIN { exit !(v > 0) }'
}

prom_query() {
    local promql="$1" task base encoded
    task=$(aws ecs list-tasks --region "${AWS_REGION}" --cluster "${ECS_CLUSTER}" \
        --service-name "${PROMETHEUS_SERVICE}" --desired-status RUNNING \
        --query 'taskArns[0]' --output text)
    if [[ -z "${task}" || "${task}" == "None" ]]; then
        echo "no running task for ${PROMETHEUS_SERVICE}" >&2
        return 1
    fi
    # Local address of the same server: keep the port and any route prefix.
    base="http://localhost:${PROMETHEUS_ENDPOINT#*:*:}"
    encoded=$(jq -rn --arg q "${promql}" '$q | @uri')
    aws ecs execute-command --region "${AWS_REGION}" --cluster "${ECS_CLUSTER}" \
        --task "${task}" --container prometheus --interactive \
        --command "wget -qO- ${base}/api/v1/query?query=${encoded}" | extract_json
}

log_labels() {
    local metric answer
    for metric in "${PI_METRIC}" "${JOB_METRIC}"; do
        answer=$(prom_query "count by (type, action, partition) (${metric})" || true)
        echo "Label values of ${metric}:"
        for label in type action partition; do
            echo "  ${label}: $(distinct_label "${label}" <<<"${answer}")"
        done
    done
}

# Prints the value of each query once all four are non-empty, as `name|check|value`
# lines; fails after ATTEMPTS.
collect_rates() {
    local attempt name kind promql value missing out
    for attempt in $(seq 1 "${ATTEMPTS}"); do
        out=""
        missing=""
        # fd 3, not stdin: `aws ecs execute-command` (Session Manager plugin) may drain stdin.
        while IFS='|' read -r -u 3 name kind promql; do
            value=$(prom_query "${promql}" | vector_value || true)
            if [[ -z "${value}" ]]; then
                missing="${missing} ${name}"
            else
                out+="${name}|${kind}|${value}"$'\n'
            fi
        done 3< <(baseline_queries)
        if [[ -z "${missing}" ]]; then
            printf '%s' "${out}"
            return 0
        fi
        echo "⏳ No samples yet for:${missing} (attempt ${attempt}/${ATTEMPTS})" >&2
        sleep "${RETRY_SECONDS}"
    done
    echo "❌ Empty result after ${ATTEMPTS} attempts for:${missing}" >&2
    return 1
}

# stdin: `name|check|value` lines, $1: expected creation rate. Prints one verdict
# line per rate and fails when a check does not hold or is unknown.
evaluate() {
    local expected="$1" name kind value failed=0
    while IFS='|' read -r name kind value; do
        [[ -n "${name}" ]] || continue
        case "${kind}" in
        tolerance)
            if within_tolerance "${value}" "${expected}" "${TOLERANCE}"; then
                echo "✅ ${name}: ${value}/s (expected ${expected}/s ±50%)"
            else
                echo "❌ ${name}: ${value}/s is outside ${expected}/s ±50%"
                failed=1
            fi
            ;;
        positive)
            if is_positive "${value}"; then
                echo "✅ ${name}: ${value}/s"
            else
                echo "❌ ${name}: ${value}/s, expected more than 0"
                failed=1
            fi
            ;;
        *)
            echo "❌ ${name}: unknown check '${kind}'"
            failed=1
            ;;
        esac
    done
    return "${failed}"
}

check() {
    local rates status=0
    rates=$(collect_rates) || status=$?
    # After the rates, so a Prometheus that was still catching up has samples by now
    # and the recorded label values are not blank. Logged on failure too, to help debug.
    log_labels
    [[ "${status}" -eq 0 ]] || return "${status}"
    evaluate "${LOAD_TESTS_START_RATE}" <<<"${rates}"
}

assert_eq() {
    if [[ "$2" != "$3" ]]; then
        echo "selftest failed: $1: got '$2', want '$3'" >&2
        exit 1
    fi
}

selftest() {
    local ok='{"status":"success","data":{"result":[{"metric":{"partition":"1","type":"PROCESS","action":"activated"},"value":[1,"4.5"]},{"metric":{"partition":"2","action":"activated"},"value":[1,"5.5"]}]}}'
    local empty='{"status":"success","data":{"result":[]}}'

    assert_eq "vector sum" "$(vector_value <<<"${ok}")" "10"
    assert_eq "vector empty" "$(vector_value <<<"${empty}")" ""
    assert_eq "vector error" "$(vector_value <<<'{"status":"error"}')" ""
    assert_eq "vector garbage" "$(vector_value <<<'not json')" ""
    assert_eq "distinct partition" "$(distinct_label partition <<<"${ok}")" "1, 2"
    assert_eq "distinct missing label" "$(distinct_label type <<<"${ok}")" "<none>, PROCESS"
    assert_eq "extract json" "$(printf 'Starting session\n%s\nExiting\n' "${ok}" | extract_json)" "${ok}"

    within_tolerance 10 10 0.5 || { echo "selftest failed: exact rate" >&2; exit 1; }
    within_tolerance 5 10 0.5 || { echo "selftest failed: lower bound" >&2; exit 1; }
    within_tolerance 15 10 0.5 || { echo "selftest failed: upper bound" >&2; exit 1; }
    ! within_tolerance 4.9 10 0.5 || { echo "selftest failed: below bound" >&2; exit 1; }
    ! within_tolerance 15.1 10 0.5 || { echo "selftest failed: above bound" >&2; exit 1; }
    is_positive 0.01 || { echo "selftest failed: positive" >&2; exit 1; }
    ! is_positive 0 || { echo "selftest failed: zero" >&2; exit 1; }

    evaluate 10 >/dev/null <<<$'process_instances_created|tolerance|9\nprocess_instances_completed|positive|8\njobs_created|positive|8\njobs_completed|positive|7' ||
        { echo "selftest failed: healthy rates" >&2; exit 1; }
    ! evaluate 10 >/dev/null <<<$'process_instances_created|tolerance|20\nprocess_instances_completed|positive|8' ||
        { echo "selftest failed: creation too high" >&2; exit 1; }
    ! evaluate 10 >/dev/null <<<$'process_instances_created|tolerance|10\njobs_completed|positive|0' ||
        { echo "selftest failed: no completed jobs" >&2; exit 1; }
    ! evaluate 10 >/dev/null <<<$'jobs_created|bogus|8' ||
        { echo "selftest failed: unknown check" >&2; exit 1; }
    # Every query row names a check evaluate knows, so a row cannot silently lose its check.
    local row_kind
    while IFS='|' read -r _ row_kind _; do
        [[ "${row_kind}" == tolerance || "${row_kind}" == positive ]] ||
            { echo "selftest failed: query row with check '${row_kind}'" >&2; exit 1; }
    done < <(baseline_queries)
    assert_eq "one tolerance row" "$(baseline_queries | grep -c '^process_instances_created|tolerance|')" "1"
    # A stubbed `aws` that drains stdin, like the Session Manager plugin can, must not
    # make collect_rates lose queries.
    # shellcheck disable=SC2317,SC2329 # invoked indirectly by prom_query; SC2317 is the pre-0.10 code
    aws() {
        case "$*" in
        *list-tasks*) echo "task-1" ;;
        *) cat >/dev/null && echo '{"status":"success","data":{"result":[{"metric":{},"value":[1,"1"]}]}}' ;;
        esac
    }
    ATTEMPTS=1 RETRY_SECONDS=0 AWS_REGION=r ECS_CLUSTER=c PROMETHEUS_SERVICE=p PROMETHEUS_ENDPOINT=h:1:9090
    assert_eq "stdin-draining exec keeps all queries" "$(collect_rates 2>/dev/null | grep -c '|1$')" "4"
    assert_eq "rates carry their check" "$(collect_rates 2>/dev/null | head -1)" "process_instances_created|tolerance|1"
    unset -f aws
    echo "selftest ok"
}

case "${1:-}" in
check) check ;;
selftest) selftest ;;
*)
    echo "usage: $0 check|selftest" >&2
    exit 2
    ;;
esac
