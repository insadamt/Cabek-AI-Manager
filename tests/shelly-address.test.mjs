/** Verify browser Shelly address rules against the backend's shared examples. */
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { normalizeShellyAddress } from "../manager/web/configuration.mjs";

const cases = JSON.parse(readFileSync(new URL("./shelly-address-cases.json", import.meta.url)));
for (const { input, expected } of cases) {
  test(`Shelly address ${JSON.stringify(input)}`, () => {
    if (expected === null) assert.throws(() => normalizeShellyAddress(input), /Shelly/);
    else assert.equal(normalizeShellyAddress(input), expected);
  });
}
