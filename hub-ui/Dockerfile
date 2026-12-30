FROM node:22-slim AS ui
WORKDIR /build
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY index.html vite.config.js ./
COPY src src
RUN npm run build

# No Node here: the office receives the built files.
FROM python:3.12-slim AS app
RUN useradd --uid 8536 --create-home cdsw
WORKDIR /home/cdsw/data-product-studio/hub-ui
COPY gateway/requirements.lock gateway/
RUN pip install --no-cache-dir --require-hashes --only-binary=:all: -r gateway/requirements.lock
COPY VERSION ./
COPY gateway/hub_gateway gateway/hub_gateway
COPY deploy deploy
COPY --from=ui /build/dist dist
USER cdsw
WORKDIR /home/cdsw
CMD ["python", "data-product-studio/hub-ui/deploy/cml/app.py"]
