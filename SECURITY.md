# Security Policy

## Supported versions

Security fixes are applied to the latest release line and to `main`. Older
minor releases are not backported.

| Version | Supported |
| ------- | --------- |
| 1.0.x   | ✅        |
| < 1.0   | ❌        |

## Reporting a vulnerability

Please report vulnerabilities **privately** — do not open a public issue.

- Preferred: use GitHub's private reporting via
  [**Report a vulnerability**](https://github.com/AlexPrediger/PAC_Simulation_Tool_in_PS_Networks/security/advisories/new)
  (Security → Advisories → Report a vulnerability).
- Alternatively, email the maintainer at alex.prediger93@gmail.com.

Please include a description, reproduction steps, and the potential impact.

You can expect an initial acknowledgement within a few days. Once a fix is
ready, we'll coordinate disclosure with you.

## Scope

This is a simulation and demonstration tool: it emulates industrial protocols
(Modbus, IEC 61850 GOOSE) and ships a local web UI. It is **not hardened for
production or exposure to untrusted networks** — do not deploy it on an
operational OT network or the public internet. Reports about the safety of
running it in unintended environments are welcome but may be documented as
known limitations rather than fixed.
