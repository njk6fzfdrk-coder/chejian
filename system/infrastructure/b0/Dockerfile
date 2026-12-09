FROM node:24-bookworm-slim@sha256:f3690d9da7fcdea20facb2f14f08cbd0f6e442164d8b4bae44f11e850597b48f
ENV NEXT_TELEMETRY_DISABLED=1
WORKDIR /app
RUN mkdir -p /b0-files && chown node:node /b0-files /app
USER node
COPY --chown=node:node package.json package-lock.json ./
RUN npm ci --no-audit --no-fund --registry=https://registry.npmjs.org
COPY --chown=node:node apps ./apps
COPY --chown=node:node infrastructure/b0 ./infrastructure/b0
COPY --chown=node:node tests/b0 ./tests/b0
RUN npm run build
ENV NODE_ENV=production
CMD ["node","node_modules/next/dist/bin/next","start","apps/b0-preview","--hostname","0.0.0.0","--port","3000"]
