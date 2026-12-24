# Security policy

## Reporting a vulnerability

Please email **iteksmart@gmail.com** with "Security" in the subject. Do not open
a public issue for a security problem. The same contact is published at
https://proofos.itechsmart.dev/.well-known/security.txt.

Include what you found, how to reproduce it, and the version or commit you
tested. We aim to:

| Step | Target |
| --- | --- |
| Acknowledge your report | 2 business days |
| Confirm or rule out the issue | 7 days |
| Fix a critical or high issue | 30 days |
| Credit you in the release notes (if you wish) | at release |

Please give us a reasonable chance to fix an issue before disclosing it, and
do not access other people's data, degrade service, or run automated scans
against systems you do not own.

## Supported versions

Security fixes go to the latest release on `main`. Agent releases are signed;
older agents are told to update by the server.

## How ProofOS is built to be checked

- Every write is an Ed25519-signed, hash-chained proof record, independently
  timestamped (RFC 3161). See `docs/PROOF-STANDARD.md`.
- Agents verify a server signature on every job before running it.
- `python scripts/ci_local.py` runs the release gates: secret scan, migrations,
  tests with coverage, dependency audits, SBOM generation and end-to-end tests.
- `python scripts/sbom.py` writes a CycloneDX software bill of materials.

The threat model and residual risks are in `docs/SECURITY.md`; the SOC 2
readiness map is in `docs/SOC2_READINESS.md`.
