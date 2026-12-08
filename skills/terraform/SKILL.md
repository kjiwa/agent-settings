---
name: terraform
description: Use when working on Terraform/HCL — .tf or .tfvars files, provider or state configuration, root or module layout, variable design, or running plan, apply, import, or state commands.
---

# Terraform conventions

A repo has one of two shapes. A **root** has a backend and is applied. A **module** repo is
sourced by roots and never applied. A rule applies to both unless it names one.

## Plan and apply
- Plan, apply, and state commands go through the repo's wrapper (`scripts/tf.sh`,
  `scripts/terraform.sh`) when it has one.
- Plan with the read-only profile and `-lock=false`. Save it with `-out=<file>` and read all of it.
- Stop and report on any destroy or replacement the task did not ask for.
- Drift the task did not cause is not applied. Narrow the saved plan with `-target` and report
  the drift.
- Apply the saved file with the admin profile, then delete it: it holds secrets in plaintext.
- Plan again after the apply. Done means no changes beyond drift already reported.
- A plan cannot show what the API will reject. After an apply, check the live resource.

## Layout
Root:
- Flat, no local submodules. Reuse comes from a module repo, one `.tf` per sourced module.
- One `.tf` per provider service, named after the service with separators stripped
  (`identitystore.tf`, `managementgroups.tf`). Cross-cutting concerns get concept files
  (`finops.tf`, `guardrails.tf`).
- Fixed roles: `variables.tf`, `terraform.tfvars` (committed), `locals.tf` (derived values only,
  never resources), `outputs.tf`, `providers.tf` (version pins and providers), `state.tf`
  (backend only).
- Several roots in one repo live in `terraform/<env>` and `terraform/<env>-state`.
- An `examples/` directory in a module repo pins like a root. It has no backend and is never
  applied.

Module repo:
- `modules/<name>/` holds `versions.tf`, `variables.tf`, `outputs.tf`, `README.md`, and
  `tests/contract.tftest.hcl`.
- Each module declares every provider it uses in `required_providers`.

## Pinning
- A module source, in a root or a module repo, pins the tag's full commit SHA and names the tag in
  a trailing comment: `source = "git::https://...?ref=<sha>" # vX.Y.Z`.
- Root: `required_version = "~> 1.15"`, provider versions exact, `.terraform.lock.hcl` committed.
- Module: `required_version = ">= 1.15"`, provider versions as `>=` floors, no lock file.
- `.terraform-version` holds the version CI installs.
- Provider bump: read the changelog's breaking sections against the repo's resources, then bump
  every root, the README, and the lock files together.

## State
Native provider backend, literal config, locking on (`use_lockfile = true` on S3, never
DynamoDB). The repo provisions its own state store with `prevent_destroy`.

## State changes
- `prevent_destroy` on irreplaceable resources.
- `import {}` adopts a pre-existing resource, with `for_each` for several.
- `moved {}` renames an address. List every instance address with `terraform state list` before
  writing the blocks.
- In a root, `moved {}` and `import {}` are scaffolding. Delete them in a later change, once the
  state has applied them and the plan is empty.
- In a published module, `moved {}` stays: removing one breaks every caller that has not
  applied it.
- `removed {}` cannot name one instance of a `for_each` resource. Use `terraform state rm`.
- Back up state before any `state mv` or `state rm`.

## Credentials and secrets
- Never in HCL. Environment variables or ambient SSO/ADC/`az login`.
- State and plan files hold values in plaintext. Use a write-only argument (`*_wo`) where the
  resource has one.
- Otherwise: `random_password` into an SSM SecureString, with `ignore_changes = [value]` when
  something else rotates it.

## Naming
Primary resource in each file is `this`; secondary resources get descriptive
`snake_case`. Variables plural for collections, singular for scalars. Locals named for
the shape they produce (`*_memberships`, filtered-subset nouns). Do not rename an existing
resource to fit a label: each rename is a state move.

## Iteration
- `for_each` over a name-keyed `map(object({...}))`. Adding an instance is a
  `terraform.tfvars` edit, not a code change.
- Composite keys join with a separator neither part can contain: `-` between `snake_case`
  keys, `/` or `:` when a part is a hyphenated name or a domain.
- `count` is a boolean toggle, or a fixed number where the keys are unknown until apply.

## Variables and outputs
- Every variable has `description` (one line, not `<<-EOT`) and `type`. `sensitive = true` on
  secret-bearing inputs.
- `validation` with `alltrue([for x in var.a : contains(keys(var.b), x.key)])` for
  cross-variable key integrity; error messages are full sentences stating why.
- Root: a default is a real value, never an empty one (`{}`, `[]`, `""`, `null`) standing in
  for unset. Delete a variable nothing sets.
- Module: defaults are the interface. Use `optional(t, default)` so omission is the safe outcome.
- An output exists only when something reads it: a root, a script, or the operator.

## Lifecycle
`ignore_changes` only for a field something else owns, with a comment naming the owner.

## Tagging
Root: one `default_tags` / `default_labels` variable defaulting to `ManagedBy = "terraform"`,
applied provider-wide (per-resource on azurerm, lowercased on GCP). A module configures no
provider.

## Provider aliasing
Only for region-locked APIs, aliased after the region in `snake_case`, with a one-line
reason. Cross-account separation uses separate repos and separate state, never aliases.

## Data sources
Label the account-identity data source `current` (e.g. `data.aws_caller_identity.current`).

## Comments
Non-obvious decisions only: provider bugs with issue numbers, API constraints found by
failing an apply, rejected alternatives, provider-version-scoped claims. `--` for
em-dashes in `.tf`, `—` in Markdown.

## Verification
- Format only the files the change touched (`terraform fmt <file>...`); `-recursive`
  rewrites unrelated drift.
- `pre-commit run --files <changed files>` where the repo has `.pre-commit-config.yaml`.
- Otherwise `terraform fmt -check -recursive -diff`, `terraform init -backend=false`,
  `terraform validate`, `tflint`, and `trivy config .`.
- Module: `terraform test` in each module directory.
- Never `terraform plan` in CI — applies are manual and CI is credential-free.
