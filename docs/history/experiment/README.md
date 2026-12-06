# Klipipe

> A glimpse into agentic insanity (maybe with a product at the end?)

**A software engineering experiment disguised as a Klipper utility.**

Klipipe is intended to bring the Klipper console into the Unix shell through Moonraker. The underlying question, however, is a little more interesting: what happens when autonomous development agents are given an objective, room to explore, and independent technical scrutiny?

## The experiment

- **Codex** develops the software and records its engineering decisions, experiments and results.
- **Claude** independently reviews the work, investigates unexpected behavior and proposes directions the original developer may have missed.
- **Sara** coordinates the project, evaluates evidence and establishes the next set of objectives.
- **Dan** owns the project and decides where this all goes.
- **The commentary booth** provides absolutely unnecessary motorsport commentary.

The agents are encouraged to choose their own implementation approaches. The objective is not to maximize the number of lines of generated code. It is to see whether independent investigation, iteration and verification produce a useful tool.

## The alleged product

A small, composable terminal utility for interacting with Klipper via Moonraker. Potential capabilities include shell pipelines, console monitoring, structured output and printer-state queries.

A local mock-qualified prototype exists. Independent review has identified improvements and opportunities. Real-printer interoperability remains unqualified.

**There is intentionally no implementation in this repository yet.** No downloads, installation instructions or releases are available. The local development history is being kept separate while the experiment unfolds.

## Further reading

- [Field notes](FIELD-NOTES.md) — a little history of the experiment.
- [Product possibilities](POSSIBILITIES.md) — ideas, not commitments.

## Frequently anticipated questions

**Is this vibe coding?**  
More like giving the vibes a test suite and an independent reviewer.

**When will it be released?**  
When the software is ready. The commentary department has no authority over release dates.

**Does it work?**  
In a mock environment, yes. On a real printer, evidence pending.

**Why does a terminal utility have a commentary booth?**  
Why doesn't yours?
