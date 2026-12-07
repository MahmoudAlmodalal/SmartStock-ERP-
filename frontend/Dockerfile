FROM node:26.14.0-bookworm-slim
WORKDIR /app
ENV NEXT_TELEMETRY_DISABLED=1
COPY package.json package-lock.json ./
RUN npm ci --strict-peer-deps --no-audit --no-fund
COPY . .
CMD ["npm", "run", "dev", "--", "--hostname", "0.0.0.0"]
