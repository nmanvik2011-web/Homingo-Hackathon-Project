# Sketch Doctor

**Sketch Doctor is an AI agent that fixes broken Arduino sketches: it compiles, lints and simulates your code, edits it, and repeats until it really works.**

Give it a sketch that won't compile, or one that builds but misbehaves (an LED that
never lights, a wrong blink rate). It reads the errors, edits the code, checks the
result again, and explains what was wrong and what it changed. If a library is
missing, it can find and install it from the official Arduino library index.

Built for Homingo Hack Days 2026 (Agents track).

## Who it is for, what it does, and what "finished" means

- **For:** students and hobbyists writing Arduino sketches who get stuck on a
  compiler error, or on a sketch that builds but does the wrong thing.
- **The one task:** take a broken sketch and return a fixed one, with a diff and a
  plain-language explanation.
- **Finished means:** the final files compile, pass the lint checks and, when the
  problem is a behaviour, behave as described in the simulator. The harness checks
  this itself, so the agent's word alone is never enough.

## How it works

```mermaid
flowchart LR
    S[Broken sketch] --> I[Initial compile + lint]
    I -->|already fine| D[Nothing to fix]
    I -->|problems| A[Agent loop]
    A -->|tool call| T[Tools]
    T --> C[compile_sketch]
    T --> F[read_file / replace_in_file / write_file]
    T --> L[search_library / install_library]
    T --> N[lint_sketch]
    T --> M[simulate_sketch]
    C -->|result| A
    F -->|result| A
    L -->|result| A
    N -->|result| A
    M -->|result| A
    A -->|stops| V[Final compile + lint by the harness]
    V --> O[Fixed sketch + diff + explanation]
```

Before the model is called, the harness compiles and lints the sketch once and
hands the model the files plus those results, which saves steps. A sketch that
is already fine is returned without calling the model at all (unless you pass a
hint). Otherwise the model picks a tool, the tool runs, and the result goes back
to the model, until it stops or reaches the step limit. Then the harness checks
the final files itself. The original sketch is never modified; the agent works
on a temporary copy.

## Beyond compile errors

Once a sketch compiles, the agent runs `lint_sketch`: a small rule-based checker
for bugs that compile fine but misbehave on the board. It catches `Serial` used
without `Serial.begin()`, a pin written with `digitalWrite()` but never set with
`pinMode()`, `=` instead of `==` in a condition, `millis()` stored in a 16-bit
`int`, `analogWrite()` on a pin without PWM (Uno/Nano), array indexes outside the array, a stray `;` after `if (...)`,
`delay(60 * 1000)` overflowing a 16-bit `int`, `analogRead()` stored in a
`byte`, and text compared with `==` instead of `strcmp()`. The checker stays silent when it can't be sure.

## A simulated board

If Node.js is installed, the agent also gets `simulate_sketch`. It runs the
compiled sketch on an emulated Arduino Uno (the open-source
[avr8js](https://github.com/wokwi/avr8js) emulator) for a few simulated seconds
and reports what the board did: the text sent over Serial, and for each digital
pin the transitions, duty cycle (PWM) and period. The agent can press buttons and
set analog voltages, so it can check symptoms such as "the LED never lights",
"it blinks too fast" or "it prints the message over and over" before and after a
fix. I2C and SPI devices are not simulated, and only the Uno and Nano are
supported.

## AI tools, models and libraries

**Model:** Anthropic Claude through the Anthropic API, using tool calling. The
default is `claude-sonnet-5-5`; change it with the `SKETCH_DOCTOR_MODEL`
environment variable.

**AI tools used to build this project:** Claude (Anthropic's AI assistant) wrote
most of the code, tests and documentation in conversation with the author, who
chose the project and directed each step. Automated tests cover the code.

**Libraries and tools:**
- Python: `anthropic` (API client), `flask` (web UI), `pytest` and `pyflakes` (development)
- `arduino-cli` and the Arduino AVR core, to compile sketches
- `avr8js`, an AVR emulator, run with Node.js to simulate an Uno
- `jsdom`, for the headless test of the web page
- Mermaid, which GitHub renders for the diagram above

## Setup

Requires Python 3.10+ (use `python3` if `python` isn't found).

1. Install [arduino-cli](https://arduino.github.io/arduino-cli/): on macOS use
   `brew install arduino-cli`; on Linux use the install script from its docs;
   on Windows download the zip from its releases page and add the folder to
   your PATH. Then run `arduino-cli core install arduino:avr` and
   `arduino-cli lib update-index`
2. `pip install -r requirements.txt`
3. Set your API key:
   - macOS/Linux: `export ANTHROPIC_API_KEY=your_key`
   - Windows PowerShell: `$env:ANTHROPIC_API_KEY="your_key"`
4. Check everything works: `python -m sketch_doctor.check`
   It checks arduino-cli, your API key (with one tiny test request to the
   model) and that each example sketch behaves as designed. Add `--no-ping` to
   skip the test request.

macOS/Linux shortcut: `bash setup.sh` installs arduino-cli, the AVR core, the
Python packages and, when Node.js is available, the board simulator for you. To
add the simulator by hand: `cd sketch_doctor/sim && npm install`. No computer? See [CODESPACES.md](CODESPACES.md) to run
everything from a phone browser.

The model can be changed with the `SKETCH_DOCTOR_MODEL` environment variable.

## Usage

Command line:

    python -m sketch_doctor.cli examples/broken_blink
    python -m sketch_doctor.cli my_sketch --fqbn arduino:avr:nano --hint "LED never turns on"
    python -m sketch_doctor.cli my_sketch/my_sketch.ino --output fixed_sketch

The original is never touched. The result is shown as a diff, and `--output`
saves the fixed sketch to a new folder. The exit code is 0 when the sketch is
fixed, 1 when it isn't, and 2 when it couldn't run.

Web UI (shows the agent's steps live, then the diff and fixed code):

    python -m sketch_doctor.web

Then open http://127.0.0.1:5000 (change the port with `--port`). It binds to localhost only and runs one job at
a time. Don't expose it publicly: the agent runs compiler commands on your
machine, and the install option changes your local Arduino libraries.

## Evaluation

`examples/` holds 32 broken sketches: 16 that fail to compile (syntax errors,
type errors, undeclared names, missing includes, missing functions, missing
libraries), 10 `runtime_*` sketches that compile but trigger a lint rule, and 6
`behavior_*` sketches that compile and lint clean but misbehave. Each `behavior_*`
folder has a `hint.txt` (the symptom, shown to the agent) and an `expect.json` (the
behaviour the simulator must see; the agent never gets that file).

    python -m sketch_doctor.eval --allow-install --runs 3

The model isn't deterministic, so `--runs 3` runs each sketch three times and
reports how many runs succeeded, plus average steps, time and tokens. Use `--only runtime_` to run a subset. The
table is printed and saved to [RESULTS.md](RESULTS.md). The two missing-library
sketches only fail if those libraries aren't already installed on your machine.
Failed runs are listed in `RESULTS.md` with the agent's explanation and a trace
of the tools it called.

## Library installs and safety

Installs are off unless you pass `--allow-install` (or tick the box in the web
UI). When on:
- only libraries returned by the agent's own search in that run can be installed
- at most 3 installs per run
- names are validated so they can never be read as command-line flags
- commands run without a shell, using only the official library index (no git
  URLs or zip files)
- file access is restricted to the sketch folder
- sketch comments and strings are untrusted input, so don't run the agent with
  `--allow-install` on sketches from sources you don't trust

## Tests

    pip install -r requirements-dev.txt
    python -m pytest

The tests use a scripted fake model and a fake compiler, so they need no API
key and no `arduino-cli`. Tests that need the real compiler (they check that every
example is broken as designed and has a fix that works) skip themselves when
`arduino-cli` isn't installed. The web page's JavaScript has a headless test too
(needs Node.js):

    cd tests/ui && npm install && node ui_test.js

GitHub Actions runs both on every push.

## Project layout

    sketch_doctor/
      agent.py    agent loop, system prompt and final verification
      tools.py    compile, file and library tools, plus safety checks
      lint.py     rule-based checks for bugs that compile but misbehave
      simulate.py runs compiled sketches in an emulated Uno and checks behaviour
      sim/        the emulator script (Node.js + avr8js)
      review.py   change report: how much did the agent change?
      cli.py      command-line interface
      web.py      web UI server (Flask)
      static/     web UI page
      eval.py     runs the agent on every example, writes RESULTS.md
      check.py    setup preflight check
    examples/       32 broken sketches
    tests/          pytest suite, plus tests/ui for the web page (Node.js)
    .github/        CI (tests) and a manual "real-run" workflow
    .devcontainer/  GitHub Codespaces setup
    setup.sh        one-command setup for macOS, Linux and Codespaces
    CODESPACES.md   run it from a phone, with Codespaces or GitHub Actions

## Design decisions

- **A real agent loop, not a fixed pipeline.** The model chooses the next step
  from real tool results, so it can read, compile, search for a library, edit
  and re-check in whatever order the problem needs.
- **Ground truth over opinion.** When the agent stops, the harness re-runs the
  compiler and the lint rules on the final files itself. A fix only counts if
  both pass, so the agent can't just claim success.
- **Behaviour in the loop.** With a simulated Uno the agent can see what a fix
  really does (blink rate, PWM duty, Serial output, button handling), and the
  evaluation scores `behavior_*` examples by what the simulator observes, not by
  what the agent says.
- **Small, reviewable changes.** Edits replace one exact piece of text, the
  prompt forbids deleting features to get a build through, and a change report
  warns when a fix removes or rewrites a lot.
- **Safe by default.** The agent works on a temporary copy of the sketch.
  Library installs are opt-in, limited, and restricted to names it searched for.
- **Honest evaluation.** The model isn't deterministic, so `eval --runs N`
  reports success rates over repeated runs instead of one lucky pass.
- **Testable without hardware.** The tests use a scripted fake model and a fake
  compiler, and the web page has a headless test.

## Limitations

- It fixes build errors, known runtime bug patterns, and behaviour the simulator
  can show (digital pins, PWM, Serial, analog inputs on an Uno or Nano). Real
  hardware is never in the loop, and I2C/SPI devices and sensors aren't modelled,
  so a clean simulation is a good sign, not proof.
- The agent may change code beyond the minimum fix. A change report flags large
  deletions, but always read the diff.
- `arduino-cli` bundles only the board core's own libraries (Wire, SPI, EEPROM,
  SoftwareSerial). Others, such as Servo, must be installed, so use
  `--allow-install` for sketches that need them.
- Built for AVR boards (Uno by default). Sketches are compiled but never uploaded
  to a board. Other boards need their core installed, and the PWM lint rule only
  knows the Uno, Nano, Mega and Leonardo.
