# Deploying the docs site

The site is served at https://ohmsynth.com. Cloudflare Workers Builds deploys it from this repo: Worker `mpe-sound-module-docs`, static assets only (no script), from `site/dist/`. Cloudflare Redirect Rules send `www.ohmsynth.com` and the old address, `soundmodule.mitchschwartz.co`, to the same page on `ohmsynth.com`. The Worker's settings are in `site/wrangler.jsonc`.

`npm run build` generates the `mpe.env` reference page from `config/mpe.env.example`, then builds the site. A broken internal link fails the build, and a failed build leaves nothing to deploy, so the last good version stays live.

No Cloudflare token goes in GitHub or on disk. Workers Builds holds its own connection to GitHub. The GitHub workflow `.github/workflows/docs-site.yml` only checks that the site builds; it never deploys.

`wrangler.jsonc` has no `account_id`, because this repo is public. Workers Builds deploys to the account it runs in.

## 1. Workers Builds settings

Worker `mpe-sound-module-docs` → **Settings** → **Build**, connected to `MitchSchwartz/MPE-Sound-Module`:

The production and preview tabs each keep their own copy of these settings: enter them in both. If a build keeps running with old settings after saving, disconnect the repo and connect it again.

| Setting | Value |
|---|---|
| Production branch | `main` |
| Root directory | `site` |
| Build command | `npm ci && npm run build` |
| Deploy command | `npx wrangler deploy` (Cloudflare's default; leave it) |
| Builds for non-production branches | On |
| Non-production branch deploy command | `npx wrangler preview` (Cloudflare's default; leave it) |
| Build watch paths: include | `*` (paths count from the root directory, so this is everything under `site/`) |
| Build watch paths: exclude | Cloudflare's pre-filled defaults are fine |

Node comes from `site/.node-version` (24). Wrangler is pinned in `site/package.json`, so `npx wrangler` uses that version.

The watch paths matter: without them, every push to the repo (appliance code included) would build the site. A change to `config/mpe.env.example` alone does not trigger a build, because the file is outside the root directory; the reference page built from it catches up on the next site build. Keep the root directory at `site`: at the repo root, Cloudflare finds the player's `requirements.txt` and fails trying to install it.

## 2. Domains and redirects

The Worker already exists and is connected to this repo. Nothing here needs doing for an ordinary change: merging to `main` publishes it.

**Domains.** Each production deploy attaches the three hostnames in the `routes` entry of `wrangler.jsonc`. Keep all three: a Redirect Rule only runs for a hostname that Cloudflare proxies. `"workers_dev": false` keeps production off `workers.dev`, while each branch build still gets its own preview address there.

**Redirects.** These are two Cloudflare Redirect Rules, one in each zone. They're set once, after `https://ohmsynth.com` is live, and deploys don't touch them.

| Zone | When incoming requests match |
|---|---|
| `mitchschwartz.co` | `http.host eq "soundmodule.mitchschwartz.co"` |
| `ohmsynth.com` | `http.host eq "www.ohmsynth.com"` |

Both are dynamic redirects with status 301 and the query string preserved. The target is `concat("https://ohmsynth.com", http.request.uri.path)`.

**After a change to either,** check the home page, one page per section, search, the `mpe.env` page, and an old `soundmodule.mitchschwartz.co` link.

**Setting it up again from nothing:** in Cloudflare, import this repo as a Worker named `mpe-sound-module-docs` (it must match `name` in `wrangler.jsonc`), with the settings in section 1. Use the account that holds both zones.
