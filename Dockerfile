FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml README.md LICENSE MANIFEST.in ./
COPY ads_mcp ./ads_mcp
RUN pip install --no-cache-dir . && useradd --create-home ads
USER ads
EXPOSE 8080
CMD ["google-ads-mcp"]
