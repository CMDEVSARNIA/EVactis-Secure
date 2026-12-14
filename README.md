# EVACTIS SECURE

A USB encryption appliance (**Evactis Station**, on a Jetson) and a Windows companion app (**Evactis Unlocker**).

- **Station** creates, unlocks, locks, verifies and permanently decrypts encrypted USB drives.
- **Unlocker** lets Windows 10/11 users unlock and lock those drives through a branded interface.

Encryption is provided by **VeraCrypt** (AES-256-XTS) using its documented volume format. Evactis contains no custom cryptography.

## Project status

**Phase 1 — Technical assessment: complete except on-device hardware inspection. Awaiting architecture approval.**
There is no destructive code in this repository.

| Document | Contents |
|---|---|
| [docs/phase1-assessment.md](docs/phase1-assessment.md) | Findings, technology comparison, feasibility |
| [docs/decisions.md](docs/decisions.md) | Decisions awaiting approval (D1–D11) |
| [ARCHITECTURE.md](ARCHITECTURE.md) | Proposed architecture |
| [SECURITY.md](SECURITY.md) | Threat model, secret handling, known limitations |
| [docs/development-log.md](docs/development-log.md) | Running log |

## Next step for the product owner

1. On the Jetson, with one **disposable** USB stick plugged in, run:
   ```bash
   bash scripts/jetson-inspect.sh          # read-only
   sudo bash scripts/jetson-inspect.sh     # more detail; still read-only
   ```
   Send back the generated `evactis-inspect-*.txt`. It contains device serial numbers, so review it before sharing.
2. Decide D1–D6 in [docs/decisions.md](docs/decisions.md).
