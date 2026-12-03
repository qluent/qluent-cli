#!/usr/bin/env node

const { spawnSync } = require("child_process");
const fs = require("fs");
const path = require("path");

const executableName = process.platform === "win32" ? "qluent.exe" : "qluent";
const executablePath = path.join(__dirname, executableName);

if (!fs.existsSync(executablePath)) {
  // The binary is downloaded by this package's postinstall script. npm 12
  // and later skip install scripts unless the package is allowed, which is
  // the usual way to arrive here, so the message leads with the command that
  // allows it. It is not the only way: QLUENT_SKIP_DOWNLOAD=1 runs the script
  // and downloads nothing, so the message does not claim to know which it was.
  console.error(
    "Qluent CLI binary is missing.\n" +
      "The usual cause is npm 12 or later skipping this package's install step. Reinstall with:\n" +
      "  npm install -g @qluent/cli --allow-scripts=@qluent/cli\n" +
      "If it was installed with QLUENT_SKIP_DOWNLOAD=1, no binary was downloaded; that setting is for development only."
  );
  process.exit(1);
}

const result = spawnSync(executablePath, process.argv.slice(2), {
  stdio: "inherit",
});

if (result.error) {
  console.error(result.error.message);
  process.exit(1);
}

process.exit(result.status ?? 1);
