import { MemoryRelay } from "../relay.js";
import { startRelayHttp } from "../relayHttp.js";
import { parseArgs } from "./args.js";

const args = parseArgs(process.argv.slice(2));
const port = args.port ? Number(args.port) : 8787;
if (!Number.isInteger(port) || port < 0) {
  console.error("invalid --port");
  process.exit(1);
}

const relay = new MemoryRelay();
const http = await startRelayHttp(port, relay);
console.error(JSON.stringify({ botBridge: "relay", url: http.url }));
