// Usage: node sim.js firmware.hex '{"seconds": 3, "inputs": [{"pin": 2, "level": 0, "at_ms": 500}], "analog": {"A0": 2.5}}'
// Runs the firmware on an emulated ATmega328P (Uno/Nano, 16 MHz) and prints a JSON summary:
// what was sent over Serial and what each digital pin did. I2C/SPI devices are not simulated.
const fs = require("fs");
const {
  CPU, avrInstruction, AVRTimer, timer0Config, timer1Config, timer2Config,
  AVRIOPort, portBConfig, portCConfig, portDConfig, PinState,
  AVRUSART, usart0Config, AVRADC, adcConfig, AVRTWI, twiConfig,
} = require("avr8js");

const CLOCK_HZ = 16e6;
const CYCLES_PER_MS = CLOCK_HZ / 1000;
const MAX_SERIAL_CHARS = 4000;
const MAX_EVENTS_PER_PIN = 12;
const WALL_CLOCK_LIMIT_MS = 25000;

function loadHex(text) {
  const program = new Uint16Array(0x4000); // 32 KB flash
  const bytes = new Uint8Array(program.buffer);
  for (const line of text.split(/\r?\n/)) {
    if (!line.startsWith(":")) continue;
    const len = parseInt(line.substr(1, 2), 16);
    const addr = parseInt(line.substr(3, 4), 16);
    if (parseInt(line.substr(7, 2), 16) !== 0) continue; // data records only
    for (let i = 0; i < len; i++) bytes[addr + i] = parseInt(line.substr(9 + i * 2, 2), 16);
  }
  return program;
}

const STATE_NAMES = { [PinState.Low]: "low", [PinState.High]: "high", [PinState.Input]: "input", [PinState.InputPullUp]: "pullup" };
const PORTS = [
  { cfg: portBConfig, pins: [8, 9, 10, 11, 12, 13, null, null] },
  { cfg: portCConfig, pins: [14, 15, 16, 17, 18, 19, null, null] }, // A0..A5
  { cfg: portDConfig, pins: [null, null, 2, 3, 4, 5, 6, 7] },        // 0 and 1 belong to Serial
];

function main() {
  const [hexPath, specText] = process.argv.slice(2);
  const spec = JSON.parse(specText || "{}");
  const seconds = Math.min(Math.max(Number(spec.seconds) || 3, 0.1), 20);
  const cpu = new CPU(loadHex(fs.readFileSync(hexPath, "utf8")));
  [timer0Config, timer1Config, timer2Config].forEach((cfg) => new AVRTimer(cpu, cfg));

  let serial = "";
  const usart = new AVRUSART(cpu, usart0Config, CLOCK_HZ);
  usart.onByteTransmit = (b) => { if (serial.length < MAX_SERIAL_CHARS) serial += String.fromCharCode(b); };

  const adc = new AVRADC(cpu, adcConfig);
  for (const [name, volts] of Object.entries(spec.analog || {})) {
    const ch = /^A\d$/i.test(name) ? Number(name.slice(1)) : Number(name);
    if (ch >= 0 && ch < 8) adc.channelValues[ch] = Number(volts);
  }

  const twi = new AVRTWI(cpu, twiConfig, CLOCK_HZ); // no devices attached: every address is NACKed
  twi.eventHandler = {
    start: () => twi.completeStart(), stop: () => twi.completeStop(),
    connectToSlave: () => twi.completeConnect(false),
    writeByte: () => twi.completeWrite(false), readByte: () => twi.completeRead(0xff),
  };

  const tracks = {}; // pin -> what it did
  const where = {};  // pin -> [port, bit]
  const driven = new Set(); // pins the caller has set explicitly; the others float (or are pulled up)
  let sampling = false;
  const nowMs = () => cpu.cycles / CYCLES_PER_MS;
  function record(pin, state) {
    let r = tracks[pin];
    const t = nowMs();
    if (!r) {
      if (state === "input") return; // pins that never leave their reset state are not reported
      r = tracks[pin] = { state: "input", since: 0, high_ms: 0, low_ms: 0, transitions: 0, rising: 0, firstRise: 0, lastRise: 0, events: [] };
    }
    if (r.state === state) return;
    if (r.state === "high") r.high_ms += t - r.since;
    if (r.state === "low") r.low_ms += t - r.since;
    r.transitions += 1;
    if (state === "high") { if (r.rising === 0) r.firstRise = t; r.lastRise = t; r.rising += 1; }
    if (r.events.length < MAX_EVENTS_PER_PIN) r.events.push([Math.round(t * 10) / 10, state]);
    r.state = state; r.since = t;
  }
  for (const p of PORTS) {
    p.port = new AVRIOPort(cpu, p.cfg);
    p.pins.forEach((pin, bit) => { if (pin !== null) where[pin] = [p.port, bit]; });
    const sample = () => {
      if (sampling) return;
      sampling = true;
      p.pins.forEach((pin, bit) => {
        if (pin === null) return;
        const st = p.port.pinState(bit);
        // An undriven input reads high when the pull-up is on (a released button) and low otherwise.
        if ((st === PinState.Input || st === PinState.InputPullUp) && !driven.has(pin)) p.port.setPin(bit, st === PinState.InputPullUp);
        record(pin, STATE_NAMES[st]);
      });
      sampling = false;
    };
    p.port.addListener(sample);
  }

  const queue = (spec.inputs || []).map((e) => ({ at: Number(e.at_ms || 0) * CYCLES_PER_MS, pin: Number(e.pin), level: !!Number(e.level) }))
    .filter((e) => where[e.pin]).sort((a, b) => a.at - b.at);
  const endCycles = Math.round(seconds * CLOCK_HZ);
  const started = Date.now();
  let qi = 0, truncated = false, counter = 0;
  while (cpu.cycles < endCycles) {
    while (qi < queue.length && cpu.cycles >= queue[qi].at) { const e = queue[qi++]; driven.add(e.pin); where[e.pin][0].setPin(where[e.pin][1], e.level); }
    avrInstruction(cpu);
    cpu.tick();
    if ((++counter & 0xfffff) === 0 && Date.now() - started > WALL_CLOCK_LIMIT_MS) { truncated = true; break; }
  }

  const simulated = nowMs();
  const pins = {};
  for (const [pin, r] of Object.entries(tracks)) {
    if (r.state === "high") r.high_ms += simulated - r.since;
    if (r.state === "low") r.low_ms += simulated - r.since;
    const driven = r.high_ms + r.low_ms;  // time the pin spent actually driven high or low
    pins[pin] = {
      transitions: r.transitions,
      high_ms: Math.round(r.high_ms), low_ms: Math.round(r.low_ms),
      duty: driven ? Math.round((r.high_ms / driven) * 1000) / 1000 : null,
      frequency_hz: r.rising > 1 ? Math.round((r.rising / (simulated / 1000)) * 10) / 10 : null,
      period_ms: r.rising > 1 ? Math.round(((r.lastRise - r.firstRise) / (r.rising - 1)) * 10) / 10 : null,
      final: r.state, first_events_ms: r.events,
    };
    if (!driven && r.transitions >= 2) {
      pins[pin].note = "only switched between input and pull-up, never driven high or low: pinMode(pin, OUTPUT) was probably never called";
    }
  }
  console.log(JSON.stringify({ ok: true, simulated_ms: Math.round(simulated), truncated, serial, pins }));
}

main();
