FROM node:20-slim AS build

WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci

COPY . .
ARG NEXT_PUBLIC_API_BASE
ARG NEXT_PUBLIC_API_KEY_REQUIRED=true
ENV NEXT_PUBLIC_API_BASE=${NEXT_PUBLIC_API_BASE} \
    NEXT_PUBLIC_API_KEY_REQUIRED=${NEXT_PUBLIC_API_KEY_REQUIRED}
RUN npm run build && npm prune --omit=dev

FROM node:20-slim

WORKDIR /app
ENV NODE_ENV=production \
    PORT=10000

COPY --from=build /app ./

EXPOSE 10000
CMD ["npm", "start", "--", "--hostname", "0.0.0.0", "--port", "10000"]
