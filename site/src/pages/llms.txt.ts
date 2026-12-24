import type { APIRoute } from 'astro';
import { intro, pagesBySection, pageUrl } from '../lib/llms';

export const GET: APIRoute = async ({ site }) => {
	const lists = (await pagesBySection()).map(
		({ label, pages }) =>
			`## ${label}\n\n${pages.map((p) => `- [${p.data.title}](${pageUrl(p, site!)}): ${p.data.description}`).join('\n')}\n`,
	);
	return new Response(
		[intro(site!), `Every page in one file: ${new URL('/llms-full.txt', site)}\n`, ...lists].join('\n'),
		{ headers: { 'Content-Type': 'text/plain; charset=utf-8' } },
	);
};
