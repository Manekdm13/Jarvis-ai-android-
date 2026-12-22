import test from "node:test";
import assert from "node:assert/strict";
import { readdirSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const migrationsDirectory = join(dirname(fileURLToPath(import.meta.url)), "../migrations/device-bridge");

test("D1 migration filenames use unique strictly increasing numeric versions", () => {
  const files = readdirSync(migrationsDirectory)
    .filter(name => name.endsWith(".sql"))
    .sort();

  assert.ok(files.length > 0, "expected at least one D1 migration file");

  const versions = files.map(filename => {
    const match = /^(\d{4})_[a-z0-9_]+\.sql$/i.exec(filename);
    assert.ok(match, "migration filename must start with a four-digit version: " + filename);
    return { filename, version: Number(match[1]) };
  });

  for (let index = 1; index < versions.length; index += 1) {
    assert.ok(
      versions[index].version > versions[index - 1].version,
      "D1 migration versions must be unique and strictly increasing: " +
        versions[index - 1].filename + " then " + versions[index].filename,
    );
  }
});
