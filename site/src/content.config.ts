import { defineCollection } from 'astro:content';
import { z } from 'astro/zod';
import { docsLoader } from '@astrojs/starlight/loaders';
import { docsSchema } from '@astrojs/starlight/schema';

// Every page says which Diátaxis kind it is, so a page never mixes a
// tutorial with reference or explanation. `landing` is the home page only.
const pageFields = z.object({
	type: z.enum(['tutorial', 'how-to', 'reference', 'explanation', 'landing']),
});

export const collections = {
	docs: defineCollection({
		loader: docsLoader(),
		schema: docsSchema({ extend: pageFields }),
	}),
};
