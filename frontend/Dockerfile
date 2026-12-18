FROM node:22-alpine AS build
WORKDIR /app
COPY frontend/package*.json ./
RUN npm install --no-audit --no-fund
COPY frontend/index.html frontend/vite.config.js ./
COPY frontend/src ./src
COPY backend/app/assets/fonts /backend/app/assets/fonts
COPY backend/app/data/production_api.md /backend/app/data/production_api.md
RUN npm run build

FROM nginx:1.27-alpine
ENV TZ=KST-9
COPY --chmod=0644 frontend/nginx.runtime.conf /etc/nginx/nginx.conf
COPY --chmod=0644 frontend/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html
# Keep the existing internal port and read-only production config mounts.
# Compose permits binding port 80 within this container's network namespace.
USER nginx
ENTRYPOINT ["nginx", "-g", "daemon off;"]
EXPOSE 80
