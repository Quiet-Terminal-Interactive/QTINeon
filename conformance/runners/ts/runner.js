"use strict";
const path = require("node:path");
const readline = require("node:readline");
const neon = require(path.join(__dirname, "../../../js-ts/dist/index.js"));

const emit = (line) => process.stdout.write(line + "\n");
const hx = (data) => {
  const buf = typeof data === "string" ? Buffer.from(data, "utf8") : Buffer.from(data);
  return buf.length === 0 ? "-" : buf.toString("hex");
};
const fail = () => {
  emit("START_FAILED");
  process.exit(0);
};
const unhex = (s) => (s === "-" ? Buffer.alloc(0) : Buffer.from(s, "hex"));

function dtls(spec) {
  const p = spec.split(":");
  if (p[0] === "server") return neon.DtlsConfig.fromKeyStore(p[1], p[2]);
  if (p[0] === "trust") return neon.DtlsConfig.withTrustStore(p[1]);
  if (p[0] === "insecure") return neon.DtlsConfig.insecureTrustAll();
  throw new Error(spec);
}

function config(args) {
  const opts = {};
  for (const arg of args) {
    const [key, value] = arg.split("=", 2);
    if (key === "dtls") {
      opts.dtlsConfig = dtls(value);
      continue;
    }
    opts[key] = value === "true" ? true : value === "false" ? false : Number(value);
  }
  return new neon.NeonConfig(opts);
}

function commands(handler) {
  const rl = readline.createInterface({ input: process.stdin });
  let chain = Promise.resolve();
  rl.on("line", (raw) => {
    const line = raw.trim().split(/\s+/);
    if (!line[0]) return;
    chain = chain.then(async () => {
      if (line[0] === "quit") process.exit(0);
      let reply;
      try {
        reply = await handler(line);
      } catch {
        reply = "ERROR";
      }
      emit(reply);
    });
  });
  rl.on("close", () => chain.then(() => process.exit(0)));
}

async function waitStarted(component) {
  while (component.state === neon.State.CREATED || component.state === neon.State.STARTING) {
    await new Promise((r) => setTimeout(r, 5));
  }
  return component.isRunning;
}

async function relay(args) {
  const r = new neon.NeonRelay("127.0.0.1", config(args));
  r.startAndRun().catch(() => { });
  if (!(await waitStarted(r))) return fail();
  emit(`READY ${r.localAddress().port}`);
  commands(async (line) => {
    if (line[0] === "state") return `STATE ${neon.State[r.state] ?? r.state}`;
    if (line[0] === "stop") {
      await r.stop();
      return "STOPPED";
    }
    return "ERROR";
  });
}

async function host(args) {
  let h;
  try {
    h = new neon.NeonHost(Number(args[0]), args[1], config(args.slice(2)));
  } catch {
    return fail();
  }
  const registry = new neon.GamePacketRegistry();
  registry.register(0x10, "POSITION", "Player position");
  h.setGamePacketRegistry(registry);
  h.setClientConnectCallback((id, name, sid) => emit(`CONNECT ${id} ${sid} ${hx(name)}`));
  h.setClientDenyCallback((name, reason) => emit(`DENY ${hx(name)} ${hx(reason)}`));
  h.setClientDisconnectCallback((id) => emit(`DISCONNECT ${id}`));
  h.setPingReceivedCallback((id) => emit(`PING ${id}`));
  h.setUnhandledPacketCallback((t, s, p, seq) => emit(`PACKET ${t} ${s} ${seq} ${hx(p)}`));
  h.setDeliveryFailedCallback((seq) => emit(`FAILED ${seq}`));
  h.startAndRun().catch(() => { });
  if (!(await waitStarted(h))) return fail();
  emit(`READY ${h.localAddress().port}`);
  commands(async (line) => {
    switch (line[0]) {
      case "send":
        return `SENT ${h.sendPacket(unhex(line[3]), Number(line[1]), Number(line[2]))}`;
      case "reliable":
        return `SENT ${h.sendReliablePacket(unhex(line[3]), Number(line[1]), Number(line[2]))}`;
      case "ack":
        return `ACKED ${h.acknowledgePacket(Number(line[1]), Number(line[2])) ? 1 : 0}`;
      case "clients": {
        const items = [...h.connectedClients()].map(([id, name]) => `${id}:${hx(name)}`);
        return `CLIENTS ${items.join(",") || "-"}`;
      }
      case "state":
        return `STATE ${neon.State[h.state] ?? h.state}`;
      case "stop":
        await h.stop();
        return "STOPPED";
    }
    return "ERROR";
  });
}

async function client(args) {
  let c;
  try {
    c = new neon.NeonClient(unhex(args[0]).toString("utf8"), config(args.slice(3)));
  } catch {
    return fail();
  }
  c.setPongCallback((p) => emit(`PONG ${p.originalTimestamp}`));
  c.setSessionConfigCallback((sc) => emit(`CONFIG ${sc.version} ${sc.tickRate} ${sc.maxPacketSize}`));
  c.setPacketTypeRegistryCallback((r) =>
    emit(`REGISTRY ${r.entries.map((e) => `${e.packetId}:${hx(e.name)}:${hx(e.description)}`).join(",") || "-"}`),
  );
  c.setUnhandledPacketCallback((t, s, p, seq) => emit(`PACKET ${t} ${s} ${seq} ${hx(p)}`));
  c.setDisconnectCallback((id) => emit(`DISCONNECT ${id}`));
  c.setDeliveryFailedCallback((seq) => emit(`FAILED ${seq}`));
  if (!(await c.connect(Number(args[1]), args[2]))) return fail();
  setInterval(() => {
    if (c.isRunning) {
      try {
        c.processPackets();
      } catch { }
    }
  }, 5);
  emit(`READY ${c.clientId}`);
  commands(async (line) => {
    switch (line[0]) {
      case "send":
        return `SENT ${c.sendPacket(unhex(line[3]), Number(line[1]), Number(line[2]))}`;
      case "reliable":
        return `SENT ${c.sendReliablePacket(unhex(line[3]), Number(line[1]), Number(line[2]))}`;
      case "ack":
        return `ACKED ${c.acknowledgePacket(Number(line[1]), Number(line[2])) ? 1 : 0}`;
      case "reconnect":
        if (await c.reconnect(Number(line[1]))) {
          return `RECONNECTED ${c.clientId}`;
        }
        return "RECONNECT_FAILED";
      case "state":
        return `STATE ${neon.State[c.state] ?? c.state}`;
      case "stop":
        await c.stop();
        return "STOPPED";
    }
    return "ERROR";
  });
}

const [mode, ...rest] = process.argv.slice(2);
({ relay, host, client })[mode](rest);
