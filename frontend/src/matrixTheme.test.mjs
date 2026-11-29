import assert from "node:assert/strict";
import test from "node:test";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import { runInNewContext } from "node:vm";
import { buildSync } from "esbuild";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { matrixCells, matrixCellTone, matrixDrilldown } from "./evaluationMetrics.js";

const components = {};
for (const name of ["R5Evaluation", "EvaluationMetrics"]) {
  const bundle = buildSync({ entryPoints: [fileURLToPath(new URL(`./${name}.jsx`, import.meta.url))], bundle: true, write: false, platform: "node", format: "cjs", packages: "external", jsx: "automatic", loader: { ".css": "empty" }, logLevel: "silent" });
  const module = { exports: {} };
  runInNewContext(bundle.outputFiles[0].text, { module, exports: module.exports, require: createRequire(import.meta.url), process });
  components[name] = module.exports;
}

test("comparison tones follow reference versus actual verdicts, including holds, without changing drilldowns", () => {
  for (const [key, , reference, actual, outcome] of matrixCells) {
    const match = reference === actual;
    assert.equal(matrixCellTone(key, 3), match ? "is-match" : "is-mismatch");
    for (const empty of [0, undefined, null, NaN, -1]) assert.equal(matrixCellTone(key, empty), match ? "is-match" : "");
    assert.deepEqual(matrixDrilldown(key), { reference_verdict: reference, verdict: actual, evaluation_outcome: outcome });
  }
  assert.equal(matrixCellTone("unknown", 3), "");
});

test("Test and Production matrices keep shared tones, text labels, selectable buttons and selected state", () => {
  const matrix = Object.fromEntries(matrixCells.map(([key]) => [key, key === "fp" ? 0 : 3]));
  const before = JSON.stringify(matrix);
  const selectedCell = "expected_hold_match";
  const testHtml = renderToStaticMarkup(createElement(components.R5Evaluation.default, { summary: { confusion_matrix: matrix }, onMatrixCell: () => {}, selectedCell }));
  const productionHtml = renderToStaticMarkup(createElement(components.EvaluationMetrics.ConfusionMatrix, { matrix, onCell: () => {}, selectedCell }));
  for (const [key] of matrixCells) {
    const tone = matrixCellTone(key, matrix[key]);
    const button = testHtml.match(new RegExp(`<button[^>]*data-matrix-cell="${key}"[^>]*>`))?.[0];
    assert.ok(button, `${key}: Test drilldown button remains available`);
    assert.ok(button.includes(`oe-matrix-cell ${tone}`));
    assert.match(button, /type="button"/);
    assert.match(button, /aria-label="[^"]+"/);
    assert.equal(button.includes('aria-pressed="true"'), key === selectedCell);
    assert.doesNotMatch(button, /disabled|tabindex="-1"/);
    const td = productionHtml.match(new RegExp(`<td class="matrix-${key} ${tone}">([\\s\\S]*?)</td>`))?.[1];
    assert.ok(td, `${key}: Production shares its comparison tone`);
    assert.match(td, /<button type="button" aria-label="[^"]+"/);
    assert.equal(td.includes('aria-pressed="true"'), key === selectedCell);
  }
  assert.match(testHtml, /<span>일치<\/span>/);
  assert.match(testHtml, /<span>불일치<\/span>/);
  assert.equal(JSON.stringify(matrix), before);
});

const css = readFileSync(new URL("./consoleDesign.css", import.meta.url), "utf8");
const declarations = body => Object.fromEntries([...body.matchAll(/(--[\w-]+)\s*:\s*([^;]+);/g)].map(([, name, value]) => [name, value.trim()]));
const common = declarations(css.match(/^:root, :root\[data-theme="light"\], :root\[data-theme="sk"\] \{([^}]+)\}/m)[1]);
const aliases = declarations(css.match(/^:root\[data-theme\], :root \{([^}]+)\}/m)[1]);
const themeColors = theme => ({ ...common, ...aliases, ...declarations(css.match(new RegExp(`^:root\\[data-theme="${theme}"\\] \\{([^}]+)\\}`, "m"))[1]) });
function resolveColor(tokens, name, seen = new Set()) {
  assert.ok(!seen.has(name), `cyclic token: ${name}`);
  seen.add(name);
  const value = tokens[name];
  const reference = value?.match(/^var\((--[\w-]+)\)$/);
  if (reference) return resolveColor(tokens, reference[1], seen);
  assert.match(value || "", /^#[\da-f]{3}(?:[\da-f]{3})?$/i, `color token: ${name}`);
  return value;
}
function luminance(hex) {
  const full = hex.length === 4 ? hex.slice(1).split("").map(value => value + value).join("") : hex.slice(1);
  const [r, g, b] = full.match(/../g).map(value => {
    const channel = Number.parseInt(value, 16) / 255;
    return channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4;
  });
  return r * 0.2126 + g * 0.7152 + b * 0.0722;
}
function contrast(first, second) {
  const values = [luminance(first), luminance(second)].sort((a, b) => b - a);
  return (values[0] + 0.05) / (values[1] + 0.05);
}

test("Light comparison colors use approved blue and red while SK and Dark retain their existing semantics", () => {
  const light = themeColors("light");
  assert.equal(resolveColor(light, "--matrix-match-text"), resolveColor(light, "--blue"));
  assert.equal(resolveColor(light, "--matrix-match-soft"), resolveColor(light, "--blue-soft"));
  assert.equal(resolveColor(light, "--matrix-mismatch-text"), resolveColor(light, "--red"));
  assert.equal(resolveColor(light, "--matrix-mismatch-soft"), resolveColor(light, "--red-soft"));
  assert.equal(resolveColor(light, "--matrix-interaction"), resolveColor(light, "--blue"));
  for (const theme of ["sk", "dark"]) {
    const tokens = themeColors(theme);
    assert.equal(resolveColor(tokens, "--matrix-match-text"), resolveColor(tokens, "--teal"));
    assert.equal(resolveColor(tokens, "--matrix-mismatch-text"), resolveColor(tokens, "--warn"));
    assert.equal(resolveColor(tokens, "--matrix-interaction"), resolveColor(tokens, "--accent"));
  }
  for (const theme of ["light", "sk", "dark"]) {
    const tokens = themeColors(theme);
    for (const state of ["match", "mismatch"]) {
      const ratio = contrast(resolveColor(tokens, `--matrix-${state}-text`), resolveColor(tokens, `--matrix-${state}-soft`));
      assert.ok(ratio >= 4.5, `${theme} ${state}: text contrast ${ratio.toFixed(2)} is below 4.5:1`);
    }
    assert.ok(contrast(resolveColor(tokens, "--matrix-interaction"), resolveColor(tokens, "--surface")) >= 3, `${theme}: interaction outline contrast`);
  }
});

test("both matrix implementations use shared tokens and preserve visible keyboard and selected outlines", () => {
  const workspace = readFileSync(new URL("./overviewEvaluationDesign.css", import.meta.url), "utf8");
  const commonMatrix = readFileSync(new URL("./evaluationMetrics.css", import.meta.url), "utf8");
  for (const source of [workspace, commonMatrix]) {
    for (const name of ["--matrix-match-text", "--matrix-match-soft", "--matrix-mismatch-text", "--matrix-mismatch-soft", "--matrix-interaction"]) assert.ok(source.includes(`var(${name}`));
    assert.match(source, /:focus-visible/);
    assert.match(source, /aria-pressed/);
  }
});
