// @ts-check
import { defineConfig } from 'astro/config';
import starlight from '@astrojs/starlight';
import starlightLinksValidator from 'starlight-links-validator';
import { sections } from './src/lib/sections.mjs';

// Versions are pinned exactly in package.json, the same as the other
// Starlight site this one copies its patterns from.
//
// The sidebar is one group per folder in src/content/docs, in the order that
// src/lib/sections.mjs lists them.
// A page joins its group by living in the folder; `sidebar.order` in its
// frontmatter sets its place.

export default defineConfig({
	// Served by a Cloudflare Worker at its own domain (DEPLOY.md).
	site: 'https://ohmsynth.com',
	base: '/',
	trailingSlash: 'ignore',
	integrations: [
		starlight({
			title: 'OhmSynth',
			logo: { src: './src/assets/brand/ohm-mark.svg', alt: '' },
			description:
				'A Raspberry Pi synth you build yourself, for MPE controllers and USB MIDI keyboards. It runs Surge XT and two samplers, with a touch screen.',
			social: [
				{ icon: 'github', label: 'GitHub', href: 'https://github.com/MitchSchwartz/MPE-Sound-Module' },
			],
			editLink: {
				baseUrl: 'https://github.com/MitchSchwartz/MPE-Sound-Module/edit/main/site/',
			},
			customCss: ['./src/styles/custom.css'],
			// Adds schema.org JSON-LD to every page.
			components: { Head: './src/components/Head.astro', Hero: './src/components/Hero.astro' },
			lastUpdated: false,
			sidebar: sections.map(([label, directory]) => ({
				label,
				items: [{ autogenerate: { directory } }],
			})),
			plugins: [starlightLinksValidator({ errorOnRelativeLinks: true })],
		}),
	],
});
