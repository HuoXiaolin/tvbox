FROM python:3.12-slim-bookworm
RUN apt-get update -qq && apt-get install -y --no-install-recommends nodejs ca-certificates \
    && pip --disable-pip-version-check install --no-cache-dir requests pycryptodome lxml beautifulsoup4
WORKDIR /check
ENV PYTHONDONTWRITEBYTECODE=1 HOME=/tmp
COPY spider.py base/spider.py
COPY python_trial.py js_trial.mjs walk.py ./
COPY catvod.mjs node_modules/catvod/index.mjs
RUN echo '{"type":"module","main":"index.mjs"}' > node_modules/catvod/package.json \
    && echo '{"type":"module"}' > package.json
USER 65534:65534
