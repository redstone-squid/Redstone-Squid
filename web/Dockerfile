# Keep in step with .tool-versions.
FROM oven/bun:1.5.0 AS bun

FROM node:24-bookworm-slim AS build

# The PWA build uses node:module.findPackageJSON, which Bun 1.5.0 lacks.
COPY --from=bun /usr/local/bin/bun /usr/local/bin/bun
# Mirror the repository layout for the files web/ reaches outside itself. Vite's import.meta.glob
# silently finds nothing when the only folder two patterns share is /.
WORKDIR /app/web
COPY web/package.json web/bun.lock ./
COPY web/patches ./patches
RUN bun install --frozen-lockfile
COPY contracts/vocabulary.json /app/contracts/vocabulary.json
COPY squid/locales/ /app/squid/locales/
COPY web/ .
RUN bun run build

FROM bun AS runtime

ENV HOST=0.0.0.0 \
    NODE_ENV=production \
    PORT=4321
WORKDIR /app
COPY --from=build --chown=bun:bun /app/web/dist ./dist
COPY --from=build --chown=bun:bun /app/web/node_modules ./node_modules
COPY --from=build --chown=bun:bun /app/web/package.json ./package.json
USER bun
EXPOSE 4321
CMD ["bun", "dist/server/entry.mjs"]
