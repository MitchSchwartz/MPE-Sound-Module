import type { APIRoute } from 'astro';
import { intro, pagesBySection, pageUrl, plainBody } from '../lib/llms';

export const GET: APIRoute = async ({ site }) => {
	const pages = (await pagesBySection()).flatMap((s) => s.pages);
	const texts = pages.map(
		(p) => `# ${p.data.title}\n\nSource: ${pageUrl(p, site!)}\n\n${p.data.description}\n\n${plainBody(p, site!)}\n`,
	);
	return new Response([intro(site!), ...texts].join('\n---\n\n'), {
		headers: { 'Content-Type': 'text/plain; charset=utf-8' },
	});
};
