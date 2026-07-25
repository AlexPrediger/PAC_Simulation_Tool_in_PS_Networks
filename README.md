# pac-sim

**A simulation and demonstration tool for communication in power supply
networks** — emulating legacy protocols and Ethernet-based IEC 61850,
end to end, with no special hardware or privileges.

[![CI](https://github.com/AlexPrediger/PAC_Simulation_Tool_in_PS_Networks/actions/workflows/ci.yml/badge.svg)](https://github.com/AlexPrediger/PAC_Simulation_Tool_in_PS_Networks/actions/workflows/ci.yml)
[![Docs](https://github.com/AlexPrediger/PAC_Simulation_Tool_in_PS_Networks/actions/workflows/docs.yml/badge.svg)](https://alexprediger.github.io/PAC_Simulation_Tool_in_PS_Networks/)
[![Python 3.13+](https://img.shields.io/badge/python-3.13%2B-blue)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

`pac-sim` models substation communication in two layers: a pure,
transport-agnostic **data model** for each protocol (usable in tests and offline
simulation) and a **transport** that puts it on the wire. A protocol **gateway**
bridges the two worlds — the classic substation data-concentrator role — and a
small **web UI** lets you build a topology and watch the messages flow live.

## Features

- **Modbus TCP** — a transport-agnostic device/register model with full
  function-code semantics, served over TCP by a pymodbus-backed simulator.
- **IEC 61850 GOOSE** — publish/subscribe over layer 2: BER-encoded APDUs, the
  `stNum`/`sqNum` state machine, link-layer framing, and staleness tracking —
  all on `bytes`, so it's fully testable without raw sockets.
- **IEC 61850 information model** — the IED / logical device / logical node /
  data object / data attribute hierarchy, plus datasets and object references.
- **Protocol gateway** — maps GOOSE dataset members to Modbus tables and Modbus
  values back into GOOSE, so a SCADA master polling Modbus sees substation
  events and vice versa.
- **GOOSE security demos** — base IEC 61850-8-1 GOOSE has no authentication, so a
  `GooseAttacker` on the LAN can forge frames: spoofing (false-data injection)
  and a high-`stNum` "poisoned GOOSE" that locks a subscriber out of genuine
  events (a denial of protection).
- **Web UI** — create GOOSE IEDs, Modbus devices, and gateways at runtime and
  watch every publish/subscribe/bridge step stream to the browser.
- **Preset scenarios** — one-click demos: a GOOSE protection trip, GOOSE→Modbus
  SCADA bridging, a Modbus command published as GOOSE, two GOOSE attack demos
  (spoofing and a poisoned-`stNum` protection lockout), and a two-IED data
  concentrator.

## Install

Requires **Python 3.13+** and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/AlexPrediger/PAC_Simulation_Tool_in_PS_Networks.git
cd PAC_Simulation_Tool_in_PS_Networks
uv sync
```

## Quick start

### Run the interactive demo

```bash
uv run pac-sim serve      # then open http://127.0.0.1:8000
```

Load a preset scenario and step through the message exchange as it happens.

### Use it as a library

```python
from pac_sim.protocols.iec61850.goose import GoosePublisher, GooseSubscriber, GooseValue

# A protection relay publishes a trip as a GOOSE frame (the exact bytes a NIC
# would put on the wire)…
publisher = GoosePublisher("RelayLD/LLN0$GO$gcb", "RelayLD/LLN0$DS", "TripGID")
frame = publisher.publish([GooseValue.boolean(True)])

# …and a subscriber decodes it back.
reception = GooseSubscriber().receive(frame)
print(reception.message.data[0].value)   # True
```

```python
from pac_sim.protocols.legacy.modbus import ModbusDevice

device = ModbusDevice(unit_id=1)
device.write_multiple_registers(0, [230, 231])
print(device.read_holding_registers(0, 2))   # [230, 231]
```

## Documentation

📖 **[API reference &amp; guide → alexprediger.github.io/PAC_Simulation_Tool_in_PS_Networks](https://alexprediger.github.io/PAC_Simulation_Tool_in_PS_Networks/)**

Generated from the source docstrings with [Quarto](https://quarto.org/) and
[quartodoc](https://machow.github.io/quartodoc/), rebuilt on every push to
`main`. Key classes and functions carry a runnable example — executed when the
docs are built (so the shown output is real) and mirrored by the test suite, so
they stay correct.

## Development

Every change is formatted, linted, strictly type-checked, and tested. The full
gate (also enforced in CI on Linux and Windows):

```bash
uv run ruff format .        # format
uv run ruff check --fix .   # lint
uv run basedpyright         # type-check (strict)
uv run pytest               # test with coverage
```

See [CONTRIBUTING.md](CONTRIBUTING.md) for setup, pre-commit hooks, and testing
conventions.

## Project layout

```
src/pac_sim/
├── protocols/
│   ├── legacy/modbus/   # Modbus device model + TCP server
│   └── iec61850/        # information model, GOOSE codec, GOOSE device
├── simulation/          # Modbus↔GOOSE gateway, runtime registry, scenarios
├── api/                 # FastAPI app + web UI
└── cli.py               # command-line surface
```

## License

Released under the [MIT License](LICENSE).
