# syntax=docker/dockerfile:1
FROM node:22-alpine AS builder
WORKDIR /app
COPY package.json package-lock.json ./
COPY src/ ./src/
COPY dist/ /app/dist/
COPY ["config/app.json", "/app/config/app.json"]
RUN npm ci && npm run build

FROM nginx:1.27-alpine
COPY --from=builder /app/dist /usr/share/nginx/html
COPY public/index.html /usr/share/nginx/html/index.html
COPY ./ /srv/fallback/
