FROM node:24-slim

WORKDIR /app

COPY package.json ./

RUN npm install --omit=dev --fetch-retries=5 --fetch-retry-mintimeout=10000 --fetch-retry-maxtimeout=60000 --fetch-timeout=120000

COPY src/ ./src/

EXPOSE 3002

CMD ["node", "src/app.js"]
