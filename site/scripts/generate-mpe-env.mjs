#!/usr/bin/env node
// Generate the mpe.env reference page from config/mpe.env.example.
//
// The example file is the source: its comments are the documentation for each
// setting, and the code that reads a setting is the authority on what it does.
// This page only lays the file out for reading. Nothing here is hand-copied,
// so the page cannot drift from the file. The output is gitignored and
// rebuilt by `npm run build` and `npm run dev`.
//
// How the file is read:
//   `# --- Title ---`            starts a section.
//   `# KEY=value` or `KEY=value`  is a setting (commented out, or set in the example).
//   Other `#` lines              are notes. Notes directly above a setting
//                                describe it and the settings that follow it
//                                until the next note or blank line.
//   A blank line                 ends a block. Notes not followed by a setting
//                                are printed as section notes.
//
// Text that looks like a host name or an IP address is replaced with a
// placeholder: this is a public site, and the example's values are examples.
//
// The script fails (exit 1) rather than write a thin page: fewer than
// MIN_SETTINGS settings or no sections means the format changed and this
// parser needs updating.

import { readFileSync, writeFileSync, mkdirSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const SOURCE = resolve(here, '../../config/mpe.env.example');
const OUTPUT = resolve(here, '../src/content/docs/reference/mpe-env.md');
const SOURCE_URL = 'https://github.com/MitchSchwartz/MPE-Sound-Module/blob/main/config/mpe.env.example';
const MIN_SETTINGS = 20;

const SECTION = /^#\s*---\s*(.+?)\s*---\s*$/;
const SETTING = /^(#\s*)?([A-Z][A-Z0-9_]*)=(.*)$/;

/** Replace host names and IP addresses with placeholders. */
export function redact(text) {
	return text
		.replace(/\b\d{1,3}(?:\.\d{1,3}){3}\b/g, '<ip-address>')
		.replace(/\b[A-Za-z0-9-]+\.local\b/g, '<hostname>');
}

/** Split `value   # comment` into value and inline comment. Quotes are kept. */
function splitInline(raw) {
	let quote = null;
	for (let i = 0; i < raw.length; i++) {
		const c = raw[i];
		if (quote) {
			if (c === quote) quote = null;
		} else if (c === '"' || c === "'") {
			quote = c;
		} else if (c === '#' && (i === 0 || /\s/.test(raw[i - 1]))) {
			return [raw.slice(0, i).trim(), raw.slice(i + 1).trim()];
		}
	}
	return [raw.trim(), ''];
}

/** Parse the example file into sections of notes and setting groups. */
export function parse(text) {
	const sections = [];
	let section = { title: 'General', notes: [], groups: [] };
	let pending = [];
	let group = null;

	const flushNotes = () => {
		if (pending.length) section.notes.push(pending.join('\n'));
		pending = [];
	};

	for (const line of text.split('\n')) {
		const trimmed = line.trim();
		const sectionMatch = trimmed.match(SECTION);
		if (sectionMatch) {
			flushNotes();
			if (section.notes.length || section.groups.length) sections.push(section);
			section = { title: sectionMatch[1], notes: [], groups: [] };
			group = null;
			continue;
		}
		if (trimmed === '' || trimmed === '#') {
			flushNotes();
			group = null;
			continue;
		}
		const setting = trimmed.match(SETTING);
		if (setting) {
			const [value, inline] = splitInline(setting[3]);
			if (pending.length || !group) {
				group = { note: pending.join('\n'), settings: [] };
				section.groups.push(group);
				pending = [];
			}
			group.settings.push({ key: setting[2], value, inline, active: !setting[1] });
			continue;
		}
		if (trimmed.startsWith('#')) {
			// A note after settings starts a new block.
			if (group && pending.length === 0) group = null;
			pending.push(trimmed.replace(/^#\s?/, ''));
			continue;
		}
		throw new Error(`generate-mpe-env: unreadable line: ${line}`);
	}
	flushNotes();
	if (section.notes.length || section.groups.length) sections.push(section);
	return sections;
}

const escape = (s) =>
	redact(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');

const slug = (s) =>
	s
		.toLowerCase()
		.replace(/[^a-z0-9]+/g, '-')
		.replace(/^-|-$/g, '');

/** Render the page. Tables are HTML so the file's text is shown as written. */
export function render(sections) {
	const out = [
		'---',
		'title: mpe.env settings',
		'description: Every setting in config/mpe.env.example, with the notes the file gives for it.',
		'type: reference',
		'sidebar:',
		'  order: 2',
		'editUrl: false',
		'---',
		'',
		`This page is built from [\`config/mpe.env.example\`](${SOURCE_URL}) each time the site is built. To change it, change that file.`,
		'',
		'On the device the settings live in `/etc/mpe/mpe.env`. A setting marked **set** has that value in the example file. The others are commented out there.',
		'',
		'Host names and IP addresses in the example are shown as placeholders.',
		'',
	];
	const seen = new Set();
	for (const section of sections) {
		let heading = section.title;
		if (seen.has(slug(heading))) heading = `${heading} (${seen.size})`;
		seen.add(slug(heading));
		out.push(`## ${escape(heading)}`, '');
		for (const note of section.notes) {
			out.push(`<p class="env-note">${escape(note)}</p>`, '');
		}
		if (!section.groups.length) continue;
		const rows = [];
		for (const g of section.groups) {
			g.settings.forEach((s, i) => {
				const value = s.value === '' ? '<em>empty</em>' : `<code>${escape(s.value)}</code>`;
				const state = s.active ? ' <strong>set</strong>' : '';
				const inline = s.inline ? `<br><span class="env-note">${escape(s.inline)}</span>` : '';
				let cells = `<td><code>${escape(s.key)}</code></td><td>${value}${state}${inline}</td>`;
				if (i === 0) {
					cells += `<td class="env-note" rowspan="${g.settings.length}">${escape(g.note)}</td>`;
				}
				rows.push(`<tr>${cells}</tr>`);
			});
		}
		out.push(
			'<table class="env-table">',
			'<thead><tr><th>Setting</th><th>Example value</th><th>Notes</th></tr></thead>',
			'<tbody>',
			...rows,
			'</tbody>',
			'</table>',
			'',
		);
	}
	return out.join('\n');
}

const isMain = process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url);
if (isMain) {
	try {
		const sections = parse(readFileSync(SOURCE, 'utf8'));
		const count = sections.reduce((n, s) => n + s.groups.reduce((m, g) => m + g.settings.length, 0), 0);
		if (sections.length === 0 || count < MIN_SETTINGS) {
			throw new Error(`found ${sections.length} sections and ${count} settings (expected at least ${MIN_SETTINGS})`);
		}
		mkdirSync(dirname(OUTPUT), { recursive: true });
		writeFileSync(OUTPUT, render(sections));
		console.log(`generate-mpe-env: ${count} settings in ${sections.length} sections -> ${OUTPUT.replace(resolve(here, '..') + '/', '')}`);
	} catch (e) {
		console.error(`generate-mpe-env: ${e.message}`);
		process.exit(1);
	}
}
