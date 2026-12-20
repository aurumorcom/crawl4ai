FROM mcr.microsoft.com/playwright:v1.52.0-noble

USER root

RUN useradd --create-home --shell /bin/bash browser \
    && mkdir -p /home/browser/.cache \
    && chown -R browser:browser /home/browser

USER browser
WORKDIR /home/browser

EXPOSE 9222

HEALTHCHECK --interval=10s --timeout=5s --retries=6 \
    CMD curl -fsS http://127.0.0.1:9222/json/version >/dev/null || exit 1

ENTRYPOINT ["/bin/bash", "-lc"]
CMD ["exec chromium --headless=new --no-sandbox --disable-dev-shm-usage --remote-debugging-address=0.0.0.0 --remote-debugging-port=9222 --user-data-dir=/tmp/crawl4ai-chromium"]
