// Runs the project's own Python in the visitor's browser: the code in live.json reads the tagged facts in
// facts.bin. No language model and no server are involved, and the question never leaves this worker.
const PYODIDE = "https://cdn.jsdelivr.net/pyodide/v0.29.3/full/";
let ready = null;

async function get(url, kind) {
  const response = await fetch(url);
  if (!response.ok) throw new Error(`${url} did not load (${response.status})`);
  return response[kind]();
}

async function boot() {
  const [live, facts, python] = await Promise.all([
    get("live.json", "json"), get("facts.bin", "arrayBuffer"),
    import(`${PYODIDE}pyodide.mjs`).then(async ({ loadPyodide }) => {
      const python = await loadPyodide({ indexURL: PYODIDE });
      await python.loadPackage("pydantic", { messageCallback() {} });
      return python;
    })]);
  const write = (path, data) => {
    python.FS.mkdirTree(path.slice(0, path.lastIndexOf("/")));
    python.FS.writeFile(path, data);
  };
  for (const [path, text] of Object.entries(live.files)) write(`/app/${path}`, text);
  write("/app/facts.bin", new Uint8Array(facts));
  write("/app/filings.json", JSON.stringify({ filings: live.filings, sha: live.facts_sha256 }));
  python.runPython(`
import hashlib, json, sys
sys.path.insert(0, "/app/src")
from secrag import verified
_data = open("/app/facts.bin", "rb").read()
_about = json.load(open("/app/filings.json", encoding="utf-8"))
if hashlib.sha256(_data).hexdigest() != _about["sha"]:
    raise ValueError("the facts file is damaged")
_store = verified.unpack(_data, _about["filings"])
def ask(question):
    return json.dumps(verified.ask(question, _store))
`);
  return python.globals.get("ask");
}

self.onmessage = async ({ data }) => {
  try {
    ready ||= boot();
    const ask = await ready;
    if (data.question == null) { self.postMessage({ id: data.id, ready: true }); return; }
    const started = performance.now();
    const result = JSON.parse(ask(data.question));
    self.postMessage({ id: data.id, result, ms: performance.now() - started });
  } catch (error) {
    ready = null; // the next question tries again from the start
    self.postMessage({ id: data.id, error: String(error && error.message || error).split("\n").filter(Boolean).pop() });
  }
};
