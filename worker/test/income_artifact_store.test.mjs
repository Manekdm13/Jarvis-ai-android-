import test from "node:test";
import assert from "node:assert/strict";
import { createCsvArtifact, readCsvArtifact, readCsvArtifactForOwner } from "../src/income_artifact_store.ts";

class MemoryD1 {
  row = null;
  prepare(query) {
    const db = this;
    let values = [];
    return {
      bind(...args) { values = args; return this; },
      async run() {
        if (query.startsWith("DELETE FROM income_artifacts")) {
          if (db.row && db.row.expires_at <= values[0]) db.row = null;
          return {};
        }
        if (query.startsWith("INSERT INTO income_artifacts")) {
          db.row = {
            artifact_id: values[0],
            filename: values[1],
            content_type: "text/csv; charset=utf-8",
            content: values[2],
            content_sha256: values[3],
            access_token_sha256: values[4],
            created_at: values[5],
            expires_at: values[6],
          };
          return {};
        }
        throw new Error("Unexpected D1 statement: " + query);
      },
      async first() {
        return db.row?.artifact_id === values[0] ? db.row : null;
      },
    };
  }
}

test("CSV artifact is downloadable with a short-lived high-entropy bearer link", async () => {
  const db = new MemoryD1();
  const now = Date.parse("2026-12-19T00:00:00.000Z");
  const artifact = await createCsvArtifact(
    db,
    "https://jarvis.example",
    "Food Packaging / Faisalabad.csv",
    '"Company","Website"\r\n"Acme","https://acme.example"',
    now,
  );
  const link = new URL(artifact.downloadUrl);
  const token = link.searchParams.get("token");
  assert.equal(link.origin, "https://jarvis.example");
  assert.equal(link.pathname, "/v1/artifacts/" + artifact.id);
  assert.equal(artifact.filename, "food-packaging-faisalabad.csv");
  assert.ok(token && token.length >= 40);
  assert.equal(db.row.access_token_sha256.includes(token), false);

  const stored = await readCsvArtifact(db, artifact.id, token, now + 1000);
  assert.equal(stored.content, '"Company","Website"\r\n"Acme","https://acme.example"');
  assert.equal(stored.filename, artifact.filename);
  assert.equal(await readCsvArtifact(db, artifact.id, "wrong-token-that-is-long-enough-for-validation", now), null);
  assert.equal(await readCsvArtifact(db, artifact.id, token, now + 7 * 24 * 60 * 60 * 1000), null);
});

test("CSV artifact rejects tampered content and oversized or insecure creation requests", async () => {
  const db = new MemoryD1();
  const now = Date.parse("2026-12-19T00:00:00.000Z");
  const artifact = await createCsvArtifact(db, "https://jarvis.example", "Leads", "safe,csv", now);
  const token = new URL(artifact.downloadUrl).searchParams.get("token");
  db.row.content = "tampered,csv";
  assert.equal(await readCsvArtifact(db, artifact.id, token, now), null);
  await assert.rejects(
    createCsvArtifact(db, "http://jarvis.example", "Leads", "csv", now),
    /HTTPS/,
  );
  await assert.rejects(
    createCsvArtifact(db, "https://jarvis.example", "Leads", "x".repeat(50_001), now),
    /50 KB/,
  );
});

test("authenticated Worker owner path can read a verified CSV artifact without exposing its public bearer token", async () => {
  const db = new MemoryD1();
  const now = Date.parse("2026-12-19T00:00:00.000Z");
  const artifact = await createCsvArtifact(db, "https://jarvis.example", "Verified leads", "company,website\\r\\nAcme,https://acme.example", now);
  const stored = await readCsvArtifactForOwner(db, artifact.id, now + 1000);
  assert.equal(stored.filename, artifact.filename);
  assert.equal(stored.content, "company,website\\r\\nAcme,https://acme.example");
  assert.equal(Object.hasOwn(stored, "downloadUrl"), false);
  assert.equal(Object.hasOwn(stored, "token"), false);
});

test("owner artifact reader rejects expired and tampered content", async () => {
  const db = new MemoryD1();
  const now = Date.parse("2026-12-19T00:00:00.000Z");
  const artifact = await createCsvArtifact(db, "https://jarvis.example", "Verified leads", "company,website", now);
  assert.equal(await readCsvArtifactForOwner(db, artifact.id, now + 7 * 24 * 60 * 60 * 1000), null);
  const second = await createCsvArtifact(db, "https://jarvis.example", "Verified leads", "company,website", now);
  db.row.content = "tampered";
  assert.equal(await readCsvArtifactForOwner(db, second.id, now), null);
});
