// The docs as plain text, for AI assistants. /llms.txt lists every page and
// /llms-full.txt holds all of them, so a builder can give an assistant one link.
// Both are made from the pages at build time, so they can't drift from the site.
import { getCollection, type CollectionEntry } from 'astro:content';
import { sections } from './sections.mjs';

type Page = CollectionEntry<'docs'>;

const byOrder = (a: Page, b: Page) =>
	(a.data.sidebar?.order ?? Infinity) - (b.data.sidebar?.order ?? Infinity) || a.id.localeCompare(b.id);

export async function pagesBySection() {
	const pages = await getCollection('docs');
	const grouped = sections.map(([label, folder]) => ({
		label,
		pages: pages.filter((p) => p.id.startsWith(`${folder}/`)).sort(byOrder),
	}));
	const listed = grouped.reduce((n, s) => n + s.pages.length, 0);
	const expected = pages.filter((p) => p.data.type !== 'landing').length;
	if (listed !== expected) throw new Error(`llms.txt lists ${listed} of ${expected} pages: is a folder missing from sections.mjs?`);
	return grouped;
}

export function intro(site: URL) {
	return `# OhmSynth

> A synth for MPE controllers and USB MIDI keyboards that you build yourself from a Raspberry Pi 5 and a 5-inch touch screen. It runs Surge XT and two FluidSynth samplers, and needs no laptop to play.

- It was called MPE Sound Module, and the code is still in a repository of that name: https://github.com/MitchSchwartz/MPE-Sound-Module
- The code can be read and changed for noncommercial use (PolyForm Noncommercial 1.0.0). That makes it source-available, not open source.
- There is no installer yet. Building one takes SSH, git and a compiler.
- Website: ${site.href}
`;
}

export const pageUrl = (page: Page, site: URL) => new URL(`/${page.id}/`, site).href;

/** A page's Markdown, with the site's own components turned into plain text. */
export function plainBody(page: Page, site: URL) {
	const text = (page.body ?? '')
		.replace(/^import .*;\n/gm, '')
		.replace(/<Walkthrough\b[^>]*?\balt="([^"]*)"[^>]*\/>/g, '(Screen recording: $1)')
		.replace(/!\[([^\]]*)\]\([^)]*\)/g, '(Picture: $1)')
		.replace(/\]\(\//g, `](${site.origin}/`)
		.trim();
	const left = page.filePath?.endsWith('.mdx') && text.replace(/```[\s\S]*?```|`[^`\n]*`/g, '').match(/<[A-Z]\w*/);
	if (left) throw new Error(`${page.id}: ${left[0]}> has no plain-text form in src/lib/llms.ts`);
	return text;
}
