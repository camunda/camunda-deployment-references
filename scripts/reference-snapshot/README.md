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
> and in CI (`internal_global_lint_terraform_test.yml`). None is published yet: `release.py` prepares
> the release assets of a tag and can create a draft release (see [Release](#release)), but running
> it, and any attestation workflow, is a human decision. A snapshot of an untagged commit is marked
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
| [`release.py`](release.py) | Release assets of a tag after two identical builds and a full verification; a draft GitHub release only with `--publish` |
| [`test_snapshot.py`](test_snapshot.py) | Unit tests: patching, lookup, zip bytes of Python and `bundle.mjs` |
| [`test_release.py`](test_release.py) | Unit tests of `release.py` on a fixture snapshot, with a stub `gh` |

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

Current size (catalog 0.2.0): 2.30 MB raw, 214 KB gzip; 558 bundles (ECS 120 of 864 combinations;
Kubernetes 438 over 11 targets of 576 combinations each: EKS 72 + 36 + 2 + 2, ROSA 72 + 36 + 2,
AKS 72 + 36, GKE 72 + 36), 13 reference sets, 58 refusal texts, about 2,090 blobs (29 MB).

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
  The release assets carry their own `SHA256SUMS`, with flat asset names (see [Release](#release)).

## Release

A release publishes one tagged snapshot as GitHub release assets, so that the docs can pin an
immutable URL and a sha256. [`release.py`](release.py) prepares it; nothing in this repository runs
it on its own, and no release has been made yet.

### 1. Rehearse and record the expected hashes

On a clean checkout of the tag (a local, unpushed tag works for the rehearsal):

```bash
git checkout 8.11.0
python3 scripts/reference-snapshot/release.py build debug/release/8.11.0 \
  --tag 8.11.0 --commit "$(git rev-parse '8.11.0^{commit}')" --expect-bundles 558
SNAPSHOT_TAG=8.11.0 CHART_DIR=<chart> ./scripts/reference-snapshot/validate.sh   # the full matrix
```

`build` refuses to package anything unless every check passes:

- the tag resolves to `--commit`, a full 40-character sha, and the working tree is that commit with
  no local change to the generators or their rules;
- two builds, in separate processes with a different umask, time zone, locale and working
  directory, are byte-identical;
- `snapshot.py verify` and `bundle-cli.mjs --check-all` pass: every blob, every bundle's zip in
  Python and in the browser's code, the record and the reference zip;
- the manifest records the tag and the commit, is `publishable`, holds `--expect-bundles` bundles,
  and, when given, its sha256 and the zip's are `--expect-manifest-sha256` and `--expect-zip-sha256`.

It prints the two hashes. Record them with the tag and the commit: they are the release's
expectations, and the build is deterministic, so a later build of the same tag must give them again.

### 2. Build the assets of the tag

```bash
python3 scripts/reference-snapshot/release.py build dist --tag 8.11.0 --commit <sha> --expect-bundles 558 \
  --expect-zip-sha256 <zip sha256> --expect-manifest-sha256 <manifest sha256>
```

`dist/` then holds the release assets. Their names depend only on the minor and the tag:

| Asset | What |
|---|---|
| `camunda-reference-<minor>-<tag>.zip` | The snapshot the docs pin and unpack |
| `camunda-reference-<minor>-<tag>-reference.zip` | The reference tree, plain files |
| `camunda-reference-<minor>-<tag>.release.json` | `tag`, `commit`, `bundles`, `manifestSha256`, and the sha256, size and download URL of each zip |
| `SHA256SUMS` | The three files above; `sha256sum -c SHA256SUMS` in a download directory |

### 3. Create the draft release

```bash
python3 scripts/reference-snapshot/release.py publish dist --tag 8.11.0 --commit <sha> \
  --expect-zip-sha256 <zip sha256> --expect-manifest-sha256 <manifest sha256>            # dry run
python3 scripts/reference-snapshot/release.py publish ... --publish                       # creates the draft
```

`publish` checks `dist/` again before it does anything: every asset against `SHA256SUMS`, no extra
file, the tag, the commit, and both expected hashes, the manifest's read from inside the zip. The
hashes are required arguments. Without `--publish` it prints the commands and sends nothing. With
`--publish` it runs `gh` with the caller's credentials:

1. `gh api repos/camunda/camunda-deployment-references/commits/<tag> --jq .sha` must be `--commit`:
   the pushed tag is the one that was built;
2. `gh release create <tag> <assets> --verify-tag --draft`: a draft, never a public release.

A maintainer reviews the draft and publishes it. With immutable releases enabled on the repository,
publishing locks the assets and the tag; that is a repository setting this tooling does not change.
Without it, a replaced asset would no longer match the docs' pin, and their build would stop.

### 4. Pin the release in the docs

In camunda-docs (`src/components/GuidedDeployment/DOWNLOADS.md`, "Move to a newer snapshot"),
once the release is published:

```bash
curl -fsSLO https://github.com/camunda/camunda-deployment-references/releases/download/8.11.0/camunda-reference-8.11-8.11.0.zip
curl -fsSLO https://github.com/camunda/camunda-deployment-references/releases/download/8.11.0/SHA256SUMS
sha256sum -c --ignore-missing SHA256SUMS
echo "<zip sha256>  camunda-reference-8.11-8.11.0.zip" | sha256sum -c
node src/components/GuidedDeployment/snapshot.js pin --from camunda-reference-8.11-8.11.0.zip \
  --url https://github.com/camunda/camunda-deployment-references/releases/download/8.11.0/camunda-reference-8.11-8.11.0.zip
node src/components/GuidedDeployment/snapshot.js fetch --require
node src/components/GuidedDeployment/generate.js      # the coverage partial, _generated/_downloads.md
# record the new goldens in snapshot-golden.json (DOWNLOADS.md, step 4)
GUIDED_REQUIRE_SNAPSHOT=1 npx jest src/components/GuidedDeployment
```

The docs build runs only `snapshot.js fetch`: the coverage partial
(`docs/self-managed/reference-architecture/guided/_generated/_downloads.md`) and
`snapshot-golden.json` are committed, and only these steps move them to the new snapshot. For the
goldens, run the reference generators of the released tag for the choice sets that
`snapshot-golden.json` names and compare their zips with the docs' zips byte for byte. Commit
`snapshot.pin.json`, the partial and `snapshot-golden.json` together.

Then check the diff of `snapshot.pin.json`:

- `zip.url` is the release asset URL, the exact one in `.release.json`, never a branch or a
  `latest` URL;
- `zip.sha256` and `zip.size` are those of `.release.json`, and `manifestSha256` is its `manifestSha256`;
- `reference.tag` is the tag, `reference.commit` the commit, and `reference.publishable` is `true`.

`fetch --require` downloads from the pinned URL and checks the zip, the manifest and every bundle.
The docs pin fails closed: a missing URL serves no download, and a mismatch stops the build.

### Attestation

No attestation exists, and `release.py` makes none. A build provenance attestation is signed with a
GitHub Actions OIDC token (Sigstore); a workstation cannot produce one. The repository has no
attestation tooling or release workflow today. When the maintainers add one, triggered on a tag, it
would run `release.py build`, attest the assets, then `release.py publish --publish`:

```yaml
permissions: { contents: write, id-token: write, attestations: write }
steps:
    - run: python3 scripts/reference-snapshot/release.py build dist --tag "$GITHUB_REF_NAME" --commit "$GITHUB_SHA" --expect-bundles <n> ...
    - uses: actions/attest-build-provenance@<sha> # pin to a commit
      with:
          subject-checksums: dist/SHA256SUMS
```

The docs would then verify the download, in addition to its sha256 pin:

```bash
gh attestation verify camunda-reference-8.11-8.11.0.zip --repo camunda/camunda-deployment-references \
  --signer-workflow camunda/camunda-deployment-references/.github/workflows/<release workflow>.yml --source-ref refs/tags/8.11.0
```

Until then the trust anchor is the sha256 pinned in the docs, checked against a deterministic build of
the tag that anyone can repeat with `release.py build`.

## Docs consumption contract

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

1. Fetch `manifest.json` (2.30 MB, 214 KB gzipped) and check it with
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

- No release, release workflow or attestation exists yet. `release.py` prepares the assets and a
  draft; running it waits for the human gate and for the ECS and Kubernetes work to be tagged.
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
