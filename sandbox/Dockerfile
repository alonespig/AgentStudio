FROM node:22-alpine
RUN apk add --no-cache git python3 py3-pip && \
    python3 -m pip install --no-cache-dir --no-compile --target /opt/checks pytest==9.0.2 ruff==0.14.10 && \
    /opt/checks/bin/ruff --version && npm install --global @openai/codex@0.180.0 && codex --version
RUN mkdir /opt/environment && python3 -m pip download --only-binary=:all: --no-deps -d /opt/studio pip==25.3
RUN apk add --no-cache chromium font-noto-cjk && npm install --prefix /opt/studio --no-audit --no-fund --ignore-scripts playwright-core@1.58.2
COPY pi/package*.json /opt/studio/pi/
RUN npm ci --prefix /opt/studio/pi --ignore-scripts --no-audit --no-fund
COPY pi/engine.mjs /opt/studio/pi/
COPY entry.mjs preview.mjs desktop.mjs build.py /opt/studio/
USER node
ENTRYPOINT ["node","/opt/studio/entry.mjs"]
