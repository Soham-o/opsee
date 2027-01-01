# Security

OP.see is a portfolio project. It runs on one computer with synthetic data, and there is no hosted service. Nobody independent has reviewed its security yet.

## Report a problem

Please do **not** open a public issue for a vulnerability. Use [Report a vulnerability](https://github.com/Soham-o/opsee/security/advisories/new) on GitHub, which only the maintainer can read. Say what is affected, how to reproduce it, and what somebody could do with it. Leave out real keys and personal data.

One person maintains this in spare time. Expect a first answer within about a week; there is no reward programme.

## What counts

| In scope | Examples |
|---|---|
| The release gate | A build becomes eligible without valid evidence; a deployment without the needed approval |
| Keys and permissions | `opsee-reader` or `opsee-deployer` can do more than planned; a key shows up in a log, page or image |
| The audit trail | An entry can be changed or removed without `verify-audit` noticing |
| The build workflow | Code of a pull request can publish or sign an image |

The same address is right for `opsee-workflows`, `opsee-gitops` and both demo services.

**Known and accepted:** plain HTTP on `127.0.0.1`, self-approval in the marked demonstration mode, and everything under "Accepted risks" in the [threat model](docs/SECURITY_AND_THREAT_MODEL.md).

## Supported version

Only the newest commit on `main`.
