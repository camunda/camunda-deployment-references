# Reference snapshot

The pinned, vendored input of the Find Your Architecture bundle generator in the docs. A snapshot
is built once per reference commit, from git, and holds:

- every supported choice set of every bundle family, already resolved by that family's own
  generator into the exact files of its bundle;
- every refused choice set, with its reasons;
- the reference tree those bundles copy: Terraform stages, modules and procedures; the
  third-party Terraform modules, vendored; a provider lock for every Terraform root.

Built this way, the docs carry no resolution rule and no knowledge of this repository's layout.
They look a choice set up, fetch its files by sha256 and write the zip. The zip's sha256 is
recorded in the manifest, so the docs can check the result.

> **Status: `camunda-reference-snapshot/v1`, preview.** Snapshots are built and validated locally
> and in CI (`internal_global_lint_terraform_test.yml`). `release.py` prepares the release assets of
> a tag (a zip per bundle, the docs manifest, the full snapshot) and creates a draft release. The
> workflow [`internal_global_reference_snapshot_release.yml`](../../.github/workflows/internal_global_reference_snapshot_release.yml)
> runs it, attested, when a maintainer dispatches it on a tag (see [Release](#release)). The one
> pre-release published so far, `8.11-alpha-04bfdef4`, predates that workflow and has no
> attestation. A snapshot of an untagged commit is marked
> `"publishable": false`. The bundle families keep their own support
> status (ECS: `preview`; Kubernetes: `product` or `reference`, render-validated only). No bundle
> has been applied or installed by CI.

| Path | What |
|---|---|
| [`snapshot.py`](snapshot.py) | Build, verify, and the Python twin of `bundle()`; maintainer commands `pin-vendor`, `lock-roots` |
| [`bundle.mjs`](bundle.mjs) | Reference implementation of the docs side: `lookup`, `bundle(choices, manifest)`, the zip writer. Browser-safe: no Node import |
| [`bundle-cli.mjs`](bundle-cli.mjs) | Its Node command line: one bundle from an unpacked snapshot, or `--check-all` |
| [`config.json`](config.json) | Families, Terraform roots, vendored module pins, where the added locks live |
| [`locks/`](locks) | Provider locks of the Terraform roots that commit none (the Kubernetes references) |
| [`validate.sh`](validate.sh) | Two builds byte-compared, checksums, every bundle in Python and Node, offline Terraform |
| [`release.py`](release.py) | Release assets of a tag after two identical builds and a full verification: a zip per bundle, `docs-manifest.json`, the full snapshot; a draft GitHub release only with `--publish`; the provenance check of the assets |
| [`internal_global_reference_snapshot_release.yml`](../../.github/workflows/internal_global_reference_snapshot_release.yml) | The release workflow: `release.py build`, the attestation, `verify-provenance`, then the draft (see [Attestation](#attestation)) |
| [`requirements-release.txt`](requirements-release.txt) | PyYAML, hash-pinned, for the release workflow |
| [`test_snapshot.py`](test_snapshot.py) | Unit tests: patching, lookup, zip bytes of Python and `bundle.mjs` |
| [`test_release.py`](test_release.py) | Unit tests of `release.py` on a fixture snapshot, 596 bundles included, with a stub `gh` that keeps the draft |
| [`test_workflow.py`](test_workflow.py) | The release workflow is `SIGNER_WORKFLOW`, with its trigger, permissions, pins and step order |

## Build and validate

```bash
just reference-snapshot                      # build the checked-out commit into debug/reference-snapshot/out, then verify
just reference-snapshot-validate             # everything below, offline after the first run

python3 scripts/reference-snapshot/snapshot.py build OUT [--tag 8.11.0] [--vendor-cache DIR]
python3 scripts/reference-snapshot/snapshot.py verify OUT
python3 scripts/reference-snapshot/snapshot.py bundle OUT aws-ecs-guided choices.json bundle.zip
node scripts/reference-snapshot/bundle-cli.mjs OUT aws-ecs-guided choices.json bundle.zip
```

`build` needs Python 3.10+ with PyYAML, git, and the network once, to clone the vendored modules at
their pinned tags. `--vendor-cache` keeps the clones. Generator code and rules come from the working
tree, so `build` refuses a working tree that is not the commit or has local changes to them.
`--allow-dirty` exists for development and marks the snapshot not publishable. A full build takes a
few seconds.

`validate.sh` checks:

1. the unit tests;
2. two builds, with a different umask, time zone, locale and working directory, are identical
   (`diff -r`);
3. `SHA256SUMS`, `snapshot.py verify`, and `bundle-cli.mjs --check-all`. Each of the last two
   assembles every bundle from the manifest and blobs, and checks every blob and every zip against
   its sha256;
4. every ECS combination against `bundle.py refusals`, and every Kubernetes target against
   `tools/bundle.py matrix`;
5. no module source in the tree is remote, and `terraform fmt -check` passes on the tree;
6. with a dead proxy and a provider filesystem mirror as the only installation source,
   `init -backend=false -lockfile=readonly` and `validate` pass for every Terraform root;
7. the ECS golden bundles, served from the snapshot: their checksums, shellcheck, and
   `bundle.py typecheck` (a mocked plan of every stage with the generated tfvars), offline;
8. with `CHART_DIR` set to the chart `build-camunda-chart.sh` builds, every Kubernetes bundle
   goes through `validate-bundle.sh` (helm lint, strict template, render checks).

Every `init` shares one provider cache (`TF_PLUGIN_CACHE_DIR`), and each root's `.terraform` and
each golden bundle are removed once checked. The scratch directory peaks at about 1.6 GB, most of
it the unpacked providers. That leaves room on a GitHub runner, where about 14 GB are guaranteed
free and the job's ECS validation keeps its own scratch.

## What a snapshot holds

```text
OUT/
├── SHA256SUMS                               # the zips, manifest.json and snapshot.json
├── camunda-reference-<minor>-<tag|commit12>.zip            # the directory below, as published
├── camunda-reference-<minor>-<tag|commit12>-reference.zip  # the reference tree, plain files
└── camunda-reference-<minor>-<tag|commit12>/
    ├── manifest.json                        # what the docs read
    ├── snapshot.json                        # provenance record
    └── blobs/<sha256>                       # content of every file the manifest or record names
```

All of it is deterministic. There is no timestamp anywhere. JSON is written with sorted keys,
one-space indent and ASCII escapes. Zips are store-only, with entries sorted by path, dated
1980-01-01 00:00, and the Unix mode as their only metadata. The same commit, tag, vendored pins and
generators give the same bytes.

### The reference tree

Read from git at the commit (`git ls-tree`, `git cat-file`), never from the working tree:

- every Terraform root of `config.json` `terraformRoots` with the closure of its local modules, the
  bundle families' own directories (rules, layers, fragments, READMEs, examples), and every file a
  bundle copies. Left out: `test/` and `tests/` directories and the generators' code and tests
  (`bundle.py`, `test_bundle.py`, `tools/`, the Kubernetes `examples/`);
- **vendored modules** under `vendor/terraform/<namespace>/<name>/<provider>/<version>/`: the
  upstream repository at its tag, checked against the pinned commit and against the sha256 of the
  vendored file set. Upstream `examples/`, `tests/`, `docs/`, `wrappers/` (at any depth), dotfiles and
  Markdown stay out; `LICENSE` (Apache-2.0 for all of them) stays in. Today: `terraform-aws-modules/vpc/aws`
  6.7.3 (ECS network) and 6.9.0, `eks/aws` 21.30.2, `kms/aws` 4.0.0 (called by EKS), `iam/aws`
  6.12.0 (Kubernetes EKS roots), and `terraform-redhat/rosa-hcp/rhcs` 1.7.7 (ROSA roots);
- **patches**: every registry module call is rewritten to the relative path of its vendored copy,
  and its `version` line is removed. Terraform refuses a version on a local source. The `=` signs
  of the remaining group are re-padded as `terraform fmt` would. A registry call without a pin,
  without a version, or with a version range stops the build. `snapshot.json` records each
  patched file with its sha256 before and after and the calls it rewrote;
- **lock overlays**: `locks/<root>/terraform.lock.hcl` becomes `<root>/.terraform.lock.hcl` when
  the commit has none. The Kubernetes references do not commit their locks; changing that would
  change their CI. A root with neither a committed lock nor an overlay stops the build, and so does
  a lock that misses a provider the root or its modules require, or has fewer than 5 platform
  hashes;
- symlinks are dereferenced (zips carry files only) and recorded in `dereferencedSymlinks`.

### manifest.json

`schema`: `camunda-reference-snapshot/v1`.

| Field | Meaning |
|---|---|
| `name` | `camunda-reference-<minor>-<tag or commit12>` |
| `reference` | `repository`, `commit`, `tag` (or `null`), `camundaMinor`, `channel`, and `publishable` (a tag, and a clean build) |
| `record` | path and sha256 of `snapshot.json` |
| `zip` | the zip format, in words (above) |
| `vendored`, `patches` | as in the record: what is not verbatim from the commit |
| `reasons` | refusal texts, referenced by index |
| `families.<id>` | `kind` (`terraform`, `helm`), `title`, `rules` (schema or `apiVersion`, versions, the sha256 of the rules as JSON, served as a blob), `camunda` (minor, channel, images), `chart`/`images` (Kubernetes), `support` (ECS), `choices` (each axis and its values, typed), `selector`, `targets` |
| `families.<id>.selector` | `axes` and `entries`: the key of the choices on those axes, mapped to `{"target": id}` or `{"refused": [reason index]}`. ECS has one target and no axis (`"[]"`) |
| `families.<id>.targets.<id>` | `title`, `graphReferences`, `axes`, `entries` (key mapped to `{"bundle": name}` or `{"refused": [...]}`, for **every** combination of the axes), `providers` (locked versions), `thirdParty` (vendored modules), and for Kubernetes `provider`, `topology`, `status` |
| `bundles.<name>` | `family`, `target`, `choices` (as the generator saw them), `status` (support status), `zip` (`sha256`, `size`), `files` (generated: `[path, mode, sha256]`), `sets` (ids of shared reference file lists), `patches` (patched paths it carries) |
| `sets.<id>` | `[path, mode, sha256]` of the `reference/…` files shared by bundles |

The key of a choice set is `JSON.stringify(axes.map(a => choices[a]))`: compact JSON of the values
in axis order. In Python that is `json.dumps(..., separators=(",", ":"))`. A missing answer is
`null`. Values are typed as in `choices`: ECS `regions` is the number `1`, Kubernetes `regions` the
string `"1"`, and `internal_load_balancer` the boolean `true`. A value is never coerced to another
type.

Current size (catalog 0.3.0): 2.34 MB raw, 209 KB gzip; 596 bundles (ECS 120 of 864 combinations;
Kubernetes 476 over 11 targets of 576 combinations each: EKS 76 + 40 + 4 + 4, ROSA 76 + 40 + 4,
AKS 76 + 40, GKE 76 + 40), 13 reference sets, 55 refusal texts, about 2,180 blobs (27 MB).

### snapshot.json

`schema`: `camunda-reference-snapshot-record/v1`. It records the reference, the sha256 of
`config.json` and of each generator (`snapshot.py`, `bundle.mjs`, `bundle-cli.mjs`, both families' `bundle.py`),
per family the sha256 of its rules and its bundle and refusal counts, the vendored modules (pin,
path, file count, file-set sha256), the patches, the lock overlays, the dereferenced symlinks,
the Terraform roots, and `tree`: `[path, mode, sha256]` of every file of the reference zip.
The vendored file-set sha256 is the sha256 of the lines `<mode in octal> <sha256>  <path>\n`,
sorted by path.

## Integrity and provenance

- `blobs/<sha256>` are content-addressed: a blob that does not hash to its name is rejected.
- `manifest.json` names every blob and the sha256 and size of every bundle zip; `snapshot.json`
  names every tree file. `manifest.json` carries the sha256 of `snapshot.json`.
- `SHA256SUMS` covers the two zips, `manifest.json` and `snapshot.json`. Its format is the one
  `sha256sum -c` reads and the one `actions/attest-build-provenance` takes as `subject-checksums`.
  The release assets carry their own `SHA256SUMS`, with flat asset names, covering every bundle zip
  and both metadata files (see [Release](#release)).

## Release

A release publishes one tagged snapshot as GitHub release assets. The docs link each choice set
straight to its own zip, an immutable asset of the release tag, and read a small docs manifest that
maps every choice set to that asset or to its refusal. The full snapshot stays in the release for
offline use and to reproduce the build. [`release.py`](release.py) prepares it. The release
workflow runs it, attested, only when a maintainer dispatches it (see [Runbook](#runbook)); nothing
runs it on a schedule or on a push.

A release needs a tag that has no release yet. On `main` that is an alpha tag,
`<minor>-alpha-<first 8 hex of the commit>`, as `8.11-alpha-04bfdef4`. `release.py` creates the
draft as a pre-release for every tag but `X.Y.Z`, and never as the latest release: the stable
releases of `internal_global_release_stable_branches.yml` own that. The weekly tags of the stable
branches, `8.x-YYwWWa`, get their release from that workflow, so `publish` refuses them (see
[Not covered yet](#not-covered-yet)).

### 1. Rehearse and record the expected hashes

On a clean checkout of the tag (a local, unpushed tag works for the rehearsal):

```bash
git checkout 8.11.0
python3 scripts/reference-snapshot/release.py build debug/release/8.11.0 \
  --tag 8.11.0 --commit "$(git rev-parse '8.11.0^{commit}')" --expect-bundles 596
SNAPSHOT_TAG=8.11.0 CHART_DIR=<chart> ./scripts/reference-snapshot/validate.sh   # the full matrix
```

`build` refuses to package anything unless every check passes:

- the tag resolves to `--commit`, a full 40-character sha, and the working tree is that commit with
  no local change to the generators or their rules;
- two builds, in separate processes with a different umask, time zone, locale and working
  directory, are byte-identical;
- `snapshot.py verify` and `bundle-cli.mjs --check-all` pass: every blob, every bundle's zip in
  Python and in the browser's code, the record and the reference zip;
- the manifest records the tag and the commit, is `publishable`, and holds `--expect-bundles`
  bundles;
- every bundle is reachable from a choice set (selector, then target), its name is a valid asset
  name, and its own choices look it up in the docs manifest;
- the release has at most 1000 assets and 1024 attestation subjects (below);
- when given, the sha256 of `manifest.json`, of the snapshot zip and of `SHA256SUMS` are
  `--expect-manifest-sha256`, `--expect-zip-sha256` and `--expect-sums-sha256`.

The assets are written to a scratch directory first and replace `DIST` only once all of them pass,
and only when `DIST` is absent, empty, or a previous release. `build` prints four hashes. Record
them with the tag and the commit: they are the release's expectations. The build is deterministic,
so a later build of the same tag must give them again. `SHA256SUMS` lists every other asset, so its
sha256 pins all of them.

### 2. Build the assets of the tag

```bash
python3 scripts/reference-snapshot/release.py build dist --tag 8.11.0 --commit <sha> --expect-bundles 596 \
  --expect-zip-sha256 <zip sha256> --expect-manifest-sha256 <manifest sha256> --expect-sums-sha256 <SHA256SUMS sha256>
```

`dist/` then holds the release assets, flat. Their names depend only on the minor, the tag and the
bundles:

| Asset | What |
|---|---|
| `<bundle>.zip` | One per bundle (596 for catalog 0.3.0), the zip `bundle()` writes for its choice sets, byte for byte. About 319 MB in all, 0.2 to 1.2 MB each |
| `docs-manifest.json` | What the docs read (see [The docs manifest](#the-docs-manifest)), 1.7 MB, 87 KB gzipped |
| `camunda-reference-<minor>-<tag>.zip` | The full snapshot: `manifest.json`, `snapshot.json`, `blobs/` |
| `camunda-reference-<minor>-<tag>-reference.zip` | The reference tree, plain files |
| `camunda-reference-<minor>-<tag>.release.json` | `tag`, `commit`, `bundles`, `manifestSha256`, the sha256, size and URL of the two zips and of `docs-manifest.json`, the count and size of the bundle assets, and the attestation expectations |
| `SHA256SUMS` | Every asset above; `sha256sum -c --ignore-missing SHA256SUMS` in a download directory. The attestation subjects |

Each `<bundle>.zip` is assembled from the snapshot's blobs and checked against the sha256 and size
the manifest records, which `bundle.mjs` checks too. A reader who downloads the asset and one who
assembles it in the browser get the same bytes.

### 3. Create the draft release

```bash
python3 scripts/reference-snapshot/release.py publish dist --tag 8.11.0 --commit <sha> --expect-bundles 596 \
  --expect-zip-sha256 <zip sha256> --expect-manifest-sha256 <manifest sha256> --expect-sums-sha256 <SHA256SUMS sha256>   # dry run
python3 scripts/reference-snapshot/release.py publish ... --publish                                                       # creates the draft
python3 scripts/reference-snapshot/release.py publish ... --publish --resume                                              # finishes it
```

`publish` checks `dist/` again before it does anything. `SHA256SUMS` must have the expected sha256,
every asset must match it, and no file may be missing or extra. The tag, the commit, the bundle
count, the snapshot zip and the manifest inside it must be the expected ones. Every bundle asset
must be the zip the manifest records. `docs-manifest.json` and `.release.json` are derived again
from that manifest and must be the same bytes. The expectations are required arguments. Without
`--publish` it prints the commands and sends nothing. With `--publish` it runs `gh` with the
caller's credentials:

1. `gh api repos/camunda/camunda-deployment-references/commits/<tag> --jq .sha` must be `--commit`:
   the pushed tag is the one that was built;
2. the tag has no release yet, draft or published (`gh api repos/…/releases`, every page);
3. `gh release create <tag> <metadata, the two snapshot zips, SHA256SUMS> --verify-tag --draft
   --latest=false`, with `--prerelease` unless the tag is `X.Y.Z`: a draft, never a public release;
4. `gh release upload <tag> <40 bundle zips>`, one batch a minute, never with `--clobber`. The run
   stops itself before 450 uploads (see Limits);
5. the draft's asset list (`gh api repos/…/releases/<id>/assets`, every page) is exactly the local
   assets, with their sizes and `sha256:` digests.

A failed upload, a pause at the hourly budget, or a draft that differs stops `publish`. It deletes
nothing. `publish --publish --resume` finishes the draft. It runs the same checks of `dist/` and of
the tag. It then requires that the tag's only release is a draft with this release's title, and that
every asset already in that draft is a local asset, fully uploaded, with the same size and digest. It
uploads only the missing assets, paced the same way, then runs step 5. It never resumes a published
release or another draft. An asset that differs stops it: delete that asset from the draft and
resume. Without `--resume`, step 2 refuses to start while any release of the tag exists.

A maintainer reviews the draft and publishes it. With immutable releases enabled on the repository,
publishing locks the assets and the tag; that is a repository setting this tooling does not change.
Without it, a replaced asset would no longer match the docs' pins, and their build would stop.

**Limits.** GitHub documents that "up to 1000 release assets may be associated with a single
release" and that each file "must be under 2 GiB"
([About releases](https://docs.github.com/en/repositories/releasing-projects-on-github/about-releases#storage-and-bandwidth-quotas)).
`actions/attest` documents that "no more than 1024 subjects can be attested at the same time". 596
bundles make 601 assets and 600 subjects, so about 399 more bundles fit. `release.py` refuses a
release past either limit; a catalog that grows past them needs another layout (bundles split
across releases, or one attestation per batch). The upload is about 320 MB per release, most of it
reference files that the bundles of one target share; the full snapshot holds them once (29 MB).

GitHub's secondary rate limits allow "no more than 80 content-generating requests per minute and
no more than 500 content-generating requests per hour"
([Rate limits for the REST API](https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api)).
A release is one create and 601 asset uploads. GitHub does not say whether uploads to
`uploads.github.com` count, so `publish` assumes they do. It sends 40 uploads, then waits a
minute, staying under the per-minute figure. It stops before 450 requests in one run, leaving margin
for other requests on the same token. For 596 bundles the first run makes 446 requests in about 11
minutes: the create, 5 assets with it, and 440 bundles. It then stops with the count left.
`publish --publish --resume`, an hour later, uploads the other 156 and checks the draft. A run that GitHub stops anyway resumes the same way.
In the release workflow, the first run fails at that pause on purpose. Re-run it an hour later: it
builds and attests again, and its `publish --resume` finishes the draft.

### 4. Pin the release in the docs

Once the release is published, the docs pin the tag, the URL and the sha256 of `docs-manifest.json`,
never a branch or a `latest` URL:

```bash
base=https://github.com/camunda/camunda-deployment-references/releases/download/8.11.0
curl -fsSLO "$base/docs-manifest.json"
curl -fsSLO "$base/SHA256SUMS"
echo "<docs-manifest.json sha256 from .release.json>  docs-manifest.json" | sha256sum -c
sha256sum -c --ignore-missing SHA256SUMS
```

The docs reader and its pin file live in camunda-docs (`src/components/GuidedDeployment`) and move
with it. Check the diff of the pin there: the tag, the commit, `docs-manifest.json`'s URL and
sha256 as `.release.json` records them, and `reference.publishable` is `true`. Docs that still
assemble bundles in the browser pin `<name>.zip` instead, with `snapshot.js pin --from <zip> --url
$base/camunda-reference-8.11-8.11.0.zip`; the full snapshot stays in every release for that.

### Attestation

[`internal_global_reference_snapshot_release.yml`](../../.github/workflows/internal_global_reference_snapshot_release.yml)
builds, attests and uploads a release. A build provenance attestation is signed with a GitHub Actions
OIDC token (Sigstore), so a workstation cannot produce one. The workflow path is the signer that
`release.py` records (`SIGNER_WORKFLOW`): change both together. `test_workflow.py` ties them and
checks the points below.

- Started by hand (`workflow_dispatch`) on a tag ref, with the four expectations of step 1 as
  inputs. A tag push cannot carry them: the hashes depend on the tagged commit, so that commit
  cannot hold them. The inputs reach the scripts through `env`, never through an expression in a
  script. GitHub runs the workflow file of the dispatched tag, so a tag can only be released when
  its commit contains the workflow.
- Order: `release.py build`, `actions/attest` with `subject-checksums: dist/SHA256SUMS`,
  `release.py verify-provenance --bundle <the attestation just made> --run`, then
  `release.py publish --publish --resume`. It never publishes the draft.
- Least privilege: `permissions: {}` at the top; the release job gets `contents: write` (create the
  draft and upload), `id-token: write` (the OIDC token Sigstore signs with) and `attestations: write`
  (store the attestation). Nothing else: `actions/attest` needs `artifact-metadata` only for
  container registry storage records.
- Every action is pinned by commit. Python and Node come from `.tool-versions`, PyYAML from
  `requirements-release.txt` with its hash; no cache is restored.
- One run per tag (`concurrency`, never cancelled), 90 minutes at most: two builds, about 600
  provenance checks and up to 446 paced uploads.
- A re-run, after the pause at the hourly upload budget or a failure, attests again; the new
  attestation verifies like the first, and `publish --resume` finishes the draft, or creates it when
  none exists yet.

**The `reference-release` environment.** The release job runs in it, so a reviewer approves every
run before the job gets its token. GitHub creates a missing environment, without protection, the
first time a job that names it runs. The workflow therefore starts with a job that names no
environment and has no permission: it reads the environment from the public API and stops the run
unless it exists with required reviewers who cannot approve their own run, no administrator bypass,
and deployment policies that are tag patterns only. Set it up before the first dispatch, in
camunda/infraex-terraform, `github/repositories.tf`, beside `terraform-plan-main`:

```hcl
data "github_team" "smx" {
  slug = "smx"
}

resource "github_repository_environment" "deployment_references_reference_release" {
  repository          = "camunda-deployment-references"
  environment         = "reference-release"
  can_admins_bypass   = false
  prevent_self_review = true

  reviewers {
    teams = [data.github_team.smx.id]
  }

  deployment_branch_policy {
    protected_branches     = false
    custom_branch_policies = true
  }
}

resource "github_repository_environment_deployment_policy" "deployment_references_reference_release" {
  repository  = github_repository_environment.deployment_references_reference_release.repository
  environment = github_repository_environment.deployment_references_reference_release.environment
  tag_pattern = "8.*"
}
```

The tags themselves are already restricted: the `team-only-tags` ruleset limits creating, updating
and deleting every tag to the maintain and admin roles and three GitHub Apps, so no further tag
ruleset is needed. Immutable releases are not enabled on the repository; enabling them would lock
the assets and the tag once a maintainer publishes the draft.

One attestation covers every asset of `SHA256SUMS`, the two metadata files included.
`SHA256SUMS` itself is not a subject; it is checked against the subjects, asset by asset.

**Verification.** For every asset, `release.py verify-provenance` checks `dist/` as `publish` does,
then prints, or runs with `--run`, the exact command:

```bash
gh attestation verify <asset> --repo camunda/camunda-deployment-references \
  --signer-workflow camunda/camunda-deployment-references/.github/workflows/internal_global_reference_snapshot_release.yml \
  --source-ref refs/tags/8.11.0 --source-digest <commit> \
  --predicate-type https://slsa.dev/provenance/v1 --cert-oidc-issuer https://token.actions.githubusercontent.com \
  --deny-self-hosted-runners
```

These values are in `docs-manifest.json` (`release.attestation`) and `.release.json`
(`attestation`). `--bundle <file>` verifies against an attestation bundle downloaded once with
`gh attestation download`, instead of asking the API for each asset. The docs need only verify
`docs-manifest.json` at build time: it pins the sha256 of every bundle zip. A reader can verify the
one zip they downloaded the same way.

A release made without the workflow has no attestation. Its trust anchor is the sha256 pinned in
the docs, checked against a deterministic build of the tag that anyone can repeat with
`release.py build`.

### Runbook

The workflow must be on the default branch before it can be dispatched, and the tag must contain
it: the first attested release is a tag of `main` after this workflow merged. The
`reference-release` environment must exist (above).

1. **Rehearse.** On a clean checkout of the commit, with the Python and Node of `.tool-versions`,
   tag it locally (`git tag 8.11-alpha-<8 hex> <commit>`, not pushed) and run step 1 of
   [Release](#release) with `--expect-bundles` set to the catalog's count. Record the four hashes
   `build` prints. Run `publish` without `--publish` to see the plan. Delete the local tag.
2. **Tag.** A maintainer creates and pushes the same tag on the same commit:
   `git tag -a 8.11-alpha-<8 hex> <commit> -m "Camunda Reference Architectures 8.11-alpha-<8 hex>"`,
   then `git push origin refs/tags/8.11-alpha-<8 hex>`.
3. **Dispatch.** `gh workflow run internal_global_reference_snapshot_release.yml --ref 8.11-alpha-<8 hex>
   -f bundles=<count> -f zip-sha256=<…> -f manifest-sha256=<…> -f sums-sha256=<…>`.
4. **Approve.** A reviewer of `reference-release` other than the dispatcher checks the tag, the
   commit and the four inputs against the rehearsal, then approves the deployment. With about 600
   bundles the run stops at the hourly upload budget; re-run it an hour later (approve again).
5. **Review the draft.** The draft is a pre-release and not the latest release. Check its asset
   count, `sha256sum -c SHA256SUMS` on a download, and one asset with the `gh attestation verify`
   command above (without `--bundle`).
6. **Publish** the draft on GitHub, leaving "Set as the latest release" unticked.
7. **Pin in the docs** (step 4 of [Release](#release)).

### The docs manifest

`docs-manifest.json`, schema `camunda-reference-docs-manifest/v1`: the snapshot's `manifest.json`
without file lists, plus the release. It is in canonical form (sorted keys, one-space indent, ASCII).

| Field | Meaning |
|---|---|
| `schema` | `camunda-reference-docs-manifest/v1` |
| `name` | The snapshot, `camunda-reference-<minor>-<tag>` |
| `reference` | `repository`, `commit`, `tag`, `camundaMinor`, `channel`, `publishable` (always `true` in a release) |
| `release.tag`, `release.url` | The tag, and its release page |
| `release.checksums` | `SHA256SUMS`: name and URL |
| `release.snapshot` | The full snapshot zip: `name`, `url`, `sha256`, `size`, `manifestSchema`, `manifestSha256` |
| `release.attestation` | What a valid build provenance names: `repository`, `signerWorkflow`, `sourceRef` (`refs/tags/<tag>`), `sourceDigest` (the commit), `predicateType`, `certOidcIssuer`, `subjects` (`SHA256SUMS`) |
| `reasons` | Refusal texts, referenced by index |
| `families` | As in `manifest.json`: `kind`, `title`, `rules` (the schema or `apiVersion`, `catalogVersion`, `graphVersion`: the graph and family compatibility), `camunda`, `support` (ECS), `choices`, `selector`, and `targets` with `graphReferences`, `status` (Kubernetes), `axes` and `entries` for **every** combination: `{"bundle": name}` or `{"refused": [reason index]}` |
| `bundles.<name>` | `family`, `target`, `status` (support status), `choices`, `zip` (`sha256`, `size`), `asset` (`name`: `<name>.zip`; `url`: `https://github.com/<repository>/releases/download/<tag>/<name>.zip`) |

The lookup is the one of `manifest.json` (below), so `lookup()` of `bundle.mjs` and of `snapshot.py`
read both. `bundle.mjs` adds `loadDocsManifest(bytes, pinnedSha256)` and `download(docs, family,
choices)`, which resolves to `{ name, url, sha256, size, status }` or `{ refused: [...] }`, and
throws when the asset is not the bundle's zip of the release tag. A docs reader should fail closed
on a URL of another repository or host, a `/releases/latest` URL, a tag other than `release.tag`,
an asset name other than `<bundle>.zip`, an accepted entry without an asset, or a sha256 that is
not 64 hex digits.

The schema major changes as the snapshot's does: only when a consumer would break.

## Docs consumption contract

From a release, the docs link to the bundle assets through `docs-manifest.json` (see
[The docs manifest](#the-docs-manifest)). The contract below is the in-browser assembly from the
full snapshot, for docs that do not use the release assets.

**At build time** (docs CI, with network):

1. Pin a snapshot by name and the sha256 of its `<name>.zip`, both committed in the docs. Use
   one snapshot per docs version: the release tag for released docs, the newest weekly or alpha
   tag for `next`. Never pin a branch or an untagged commit (`reference.publishable` must be
   `true`).
2. Download `<name>.zip` and `SHA256SUMS` from the reference release (see [Release](#release)). Check
   the zip's sha256 against the pin, and the attestation once one is published. Unpack it.
3. Ship `manifest.json` and `blobs/` as static assets, and compile the sha256 of `manifest.json`
   into the page. `snapshot.json` and the reference zip are not needed in the browser.

**In the browser**, on click:

1. Fetch `manifest.json` (2.34 MB, 209 KB gzipped) and check it with
   `loadManifest(bytes, pinnedSha256)`.
2. Map the reader's answers to the family's `choices`. For Kubernetes the axes are the graph
   question ids and the values are strings. For ECS the axes are the contract's choices.
3. Call `bundle(choices, manifest, { family, fetchBlob })`. It looks the choices up, fetches 89
   to 181 blobs (0.2 to 1.1 MB), checks each sha256, writes the zip and checks its sha256 and size
   against the manifest.
4. Offer `result.zip` for download as `<result.name>.zip`.

`bundle(choices, manifest, { family, fetchBlob })`:

- `choices`: an object of answers. Answers the family does not read are ignored, so the docs can
  pass their whole answer set. A wrong type or an unknown value is a refusal.
- `manifest`: the parsed `manifest.json`.
- `family`: `"aws-ecs-guided"` or `"kubernetes-production-bundles"`; new families add keys.
- `fetchBlob(sha256)`: resolves to the bytes (`Uint8Array`) of `blobs/<sha256>`.
- Resolves to `{ name, zip, sha256, status }`, or to `{ refused: [reason, …] }`. Throws when a
  blob or the zip does not match its sha256: a corrupted or mixed-up deployment, never a choice
  problem.

```js
import { loadManifest, bundle } from "./bundle.mjs";

const manifest = await loadManifest(new Uint8Array(await (await fetch("/snapshot/manifest.json")).arrayBuffer()), MANIFEST_SHA256);
const fetchBlob = async (d) => new Uint8Array(await (await fetch(`/snapshot/blobs/${d}`)).arrayBuffer());

await bundle({ regions: 1, vpc: "create", database: "burstable", backup: "create", tls: "http",
               internal_load_balancer: true, identity: "basic", management_plane: "none" },
             manifest, { family: "aws-ecs-guided", fetchBlob });
// → { name: "camunda-8.11-aws-ecs-cluster-<8 hex>", zip: Uint8Array, sha256: "…", status: "preview" }

await bundle({ platform: "eks", regions: "1", storage: "search", signIn: "oidc", tls: "https", connect: "yes",
               analyze: "no", design: "no", managementPlane: "identity", retention: "weeks", backup: "none" },
             manifest, { family: "kubernetes-production-bundles", fetchBlob });
// → { name: "camunda-8.11-eks-single-region-<8 hex>", zip, sha256, status: "product" }

await bundle({ platform: "ec2", regions: "1", storage: "search" }, manifest, { family: "kubernetes-production-bundles", fetchBlob });
// → { refused: ["aws-ec2-single-region: Amazon EC2 is not Kubernetes."] }
```

The docs own the choice model, the mapping of graph answers to each family's axes, the UI and the
support wording. They must not compute anything but the lookup key, edit a file, or derive a path.
Everything the zip holds, the bundle's `camunda-bundle.lock.json` included, comes from the
manifest. `bundle.mjs` is the reference to copy or import: it imports no Node module and reads no
`process` (a unit test checks it), so webpack, the bundler of the docs, takes it for the browser
as is. The Node command line is in `bundle-cli.mjs`. Its zip writer is tested byte for byte
against Python's `zipfile`, and every bundle of every snapshot is assembled by it in `validate.sh`.

## Versioning and upgrades

- The schema major (`/v1`) changes only when a consumer would break: a renamed or removed field, a
  different key or zip format. New fields, families, targets, choices or values are additive and
  keep `v1`. `bundle.mjs` refuses a manifest of another schema.
- Each family keeps its own versions: the ECS contract `schema`; the Kubernetes `apiVersion`,
  `catalogVersion` and `graphVersion`. They are in `families.<id>.rules`. The docs check that
  `graphVersion` is the version of their graph.
- One snapshot per reference tag, made once and stored, never rebuilt later. A rebuild of the same
  commit gives the same bytes, but only with the same vendored pins and generators. The locks
  pin the providers, so the snapshot does not drift with the registry.
- **Docs upgrade:** change the pinned name and zip sha256, rebuild. The diff of the two manifests
  shows what changed per bundle (zip sha256, files).
- **User upgrade:** each bundle's lock records its choices. Generate the bundle again with them
  against the newer snapshot, compare the two locks, keep the filled-in `config/` (ECS) or
  environment (Kubernetes) and the state, then apply.
- **More clouds:** a new family is a `config.json` entry, a generator with the same shape (render
  a choice set into files, or refuse with reasons), and a branch in `build`. The manifest gains a
  key under `families`. Consumers iterate the families, so the interface does not change.

## Maintenance

| Change | Then |
|---|---|
| Renovate bumps a registry module version in the reference | **The Renovate pull request goes red, and automerge is blocked.** The snapshot step of `internal_global_lint_terraform_test.yml` stops at `… which config.json does not vendor`. That also holds for a bump in `aws/modules/eks-cluster`, which the EKS suites share. On the Renovate branch, add the pin (repository, tag, commit) to `config.json`, run `snapshot.py pin-vendor` (network), review the upstream diff, drop the pin no one calls, and push. Nothing in `.github/renovate.json5` flags these pull requests yet |
| A provider constraint changes in a Kubernetes root, or a root is added to `terraformRoots` | `snapshot.py lock-roots` (terraform, network) writes the missing locks. Delete the overlay first to refresh one |
| A root starts committing its own lock | Delete its overlay: a lock in both places stops the build |
| A bundle family adds a target or a Terraform root | Add the root to `terraformRoots`. The build checks that every root has a lock |

## Not covered yet

- Two graph references have no bundle, by decision, so their default path in Find Your Architecture
  ends without a download: `aws-ec2-single-region` (`aws/compute/ec2-single-region`) and
  `aws-ecs-dual-region` (`aws/containers/ecs-dual-region-fargate`). No family packages them: the
  Kubernetes family refuses EC2, and the guided ECS contract refuses two regions (EVOLVE-DUAL.md is a
  runbook). Both references also always deploy Connectors, where the docs default to none. The docs
  link to their guides instead. A later family that bundles a copy of each reference, with a
  Connectors toggle in both and the docs routing `ec2` and two-region `ecs` to it, would close this.
  Every other default path has a bundle.
- No attested release exists yet. The release workflow needs the `reference-release` environment
  (camunda/infraex-terraform, see [Attestation](#attestation)) and a tag of a commit that contains
  the workflow. Its OIDC signing, the attestation API and the upload have only run in unit tests
  with a stub `gh`, never against GitHub.
- The stable branches' weekly tags, `8.x-YYwWWa`, each get a release from
  `internal_global_release_stable_branches.yml`, and only its GitHub App may create them. `publish`
  refuses a tag that has a release, so the snapshot of a stable branch has no tag to be released on
  yet: attaching it to the weekly release, or a tag of its own, is a decision for the maintainers.
- The bundle assets change how the bundles are delivered, not what they hold. The Kubernetes
  bundles still carry the Helm values this repository renders; whether those snippets should move
  to camunda-platform-helm is a separate, open decision.
- The CI step runs in `internal_global_lint_terraform_test.yml`. That workflow is triggered by
  `aws/**/*.tf` changes and pushes to `main`, not by a change to this directory, `generic/` or a
  lock. The pre-commit hook `reference-snapshot-tests` runs the unit tests on every change here.
- Python's `zipfile` writes the bytes the zip contract states with Python 3.11 (tested). A Python
  that writes other bytes fails the build: the build compares both families' zips with its own,
  and `validate.sh` compares them with `bundle.mjs`.
- Renovate bumps of the vendored modules fail CI until someone pins the new version (see
  Maintenance). A `packageRules` entry in `.github/renovate.json5` could turn automerge off for
  them and put the procedure in the pull request; that is left to the maintainers.
- No snapshot bundle has been applied, planned against AWS or Azure, or installed on a cluster.
