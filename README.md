# PAC_Simulation_Tool_in-PS_Networks

Development of a Simulation and Demonstration Tool for Communication in Power
Supply Networks: Emulation of Legacy Protocols and Ethernet-Based IEC 61850
Communication.

[![CI](https://github.com/AlexPrediger/PAC_Simulation_Tool_in_PS_Networks/actions/workflows/ci.yml/badge.svg)](https://github.com/AlexPrediger/PAC_Simulation_Tool_in_PS_Networks/actions/workflows/ci.yml)
[![Docs](https://github.com/AlexPrediger/PAC_Simulation_Tool_in_PS_Networks/actions/workflows/docs.yml/badge.svg)](https://alexprediger.github.io/PAC_Simulation_Tool_in_PS_Networks/)

## Documentation

📖 **[API reference &amp; guide → alexprediger.github.io/PAC_Simulation_Tool_in_PS_Networks](https://alexprediger.github.io/PAC_Simulation_Tool_in_PS_Networks/)**

The full API reference is generated from the source docstrings with
[Quarto](https://quarto.org/) and [quartodoc](https://machow.github.io/quartodoc/),
and is rebuilt automatically on every push to `main`. Every class and function
carries a runnable example (executed as doctests in CI, so they stay correct).

Build it locally:

```bash
uv sync
cd docs
uv run quartodoc build   # generate the reference pages from the docstrings
quarto preview           # live-reloading local site (needs the Quarto CLI)
```
