/* F52, look of the screen: the bar of the sum leaves the light controls in view, and the keys
   are told where she already looks. */
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");

const read = (name) => fs.readFileSync(`fotolote/static/${name}`, "utf8");
const HTML = read("index.html");
const CSS = read("css/40-bancada.css").replace(/\/\*[\s\S]*?\*\//g, "");
const OPEN = ".workspace:has(#sum-bar:not(.hidden))";
/* The declarations of every rule whose selector list has this one. */
const rule = (selector) => [...CSS.matchAll(/([^{}]+)\{([^{}]*)\}/g)]
  .filter((m) => m[1].split(",").some((s) => s.trim() === selector))
  .map((m) => m[2]).join(" ");

test("with the bar open the footer gives its room to the controls", () => {
  assert.match(rule(`${OPEN} #step2-actions:not(:has(.autosave-failed))`), /display:\s*none/);
  assert.match(rule(`${OPEN} #step2-actions > :not(.autosave-failed)`), /display:\s*none/);
  assert.match(rule(`${OPEN} .keys-hint`), /display:\s*none/);
});

test("the bar is one row and only its Aplicar looks primary", () => {
  assert.match(rule(".sum-bar"), /flex-wrap:\s*nowrap/);
  assert.match(rule(".sum-bar .btn"), /flex:\s*none/);
  assert.match(rule(`${OPEN} #btn-sel-apply`), /background:\s*var\(--card\)/);
  assert.match(rule(`${OPEN} #btn-ov-export`), /background:\s*var\(--card\)/);
});

test("the keys are told in the bar, the grid help, the ? and the titles", () => {
  const bar = HTML.match(/<section id="sum-bar"[\s\S]*?<\/section>/)[0];
  assert.match(bar, /- = mudam o valor; , \. trocam o controle/);
  assert.match(HTML.match(/<span class="ov-help"[\s\S]*?<\/span>/)[0], />[^<]*- = , \.[^<]*</);
  assert.match(HTML.match(/<span class="filmstrip-help"[\s\S]*?<\/span>/)[0], />[^<]*- =[^<]*</);
  assert.match(HTML.match(/<div id="legend-pop"[\s\S]*?<\/div>/)[0], /- = mudam/);
  for (const id of ["exposure", "highlights", "shadows", "whites", "blacks", "temperature"]) {
    assert.match(HTML, new RegExp(`id="lbl-${id}" title="[^"]*- = mudam`), id);
  }
  assert.match(HTML, /<p class="helper-text keys-hint" title="[^"]+">[^<]{1,50}<\/p>/);
});
