#!/usr/bin/env node

const { spawnSync } = require("child_process");
const fs = require("fs");
const path = require("path");

const executableName = process.platform === "win32" ? "qluent.exe" : "qluent";
const executablePath = path.join(__dirname, executableName);

if (!fs.existsSync(executablePath)) {
  // The binary is downloaded by this package's postinstall script. npm 12
  // and later skip install scripts unless the package is allowed, which is
  // the usual way to arrive here, so the message names the command that
  // allows it.
  console.error(
    "Qluent CLI binary is missing: npm did not run this package's install step.\n" +
      "Reinstall with:\n" +
      "  npm install -g @qluent/cli --allow-scripts=@qluent/cli\n" +
      "(QLUENT_SKIP_DOWNLOAD=1 also leaves it missing; use that only in development.)"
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
