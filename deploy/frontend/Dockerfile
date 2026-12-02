# Compile the unchanged frontend with its native API setting; depends on Node and Nginx.
FROM node:22-bookworm-slim AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
ENV VITE_APP_MODE=connected VITE_API_BASE_URL=""
# A partial component release would otherwise build a disconnected preview.
RUN grep -q VITE_APP_MODE src/lib/api.ts \
    || { echo 'Install the same-origin Cabek Frontend release with this Manager version.' >&2; exit 1; }
RUN npm run build
FROM nginx:1.27-alpine
COPY --from=build /app/dist /usr/share/nginx/html
COPY --from=deployment frontend/default.conf.template /etc/nginx/conf.d/default.conf
EXPOSE 80
