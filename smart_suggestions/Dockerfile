ARG BUILD_FROM
FROM $BUILD_FROM

# Install Python and core packages via apk
RUN apk add --no-cache python3 py3-pip py3-aiohttp py3-yaml

# Install AI SDKs via pip (not in Alpine repos).
# brotli>=1.2 is required: Alpine's 1.1.0 (pulled in by py3-aiohttp) breaks the
# SDK's HTTP client on every br-compressed reply, after the request is billed.
RUN pip3 install --no-cache-dir --break-system-packages "anthropic>=2.25,<3" "pydantic>=2.9,<3" "brotli>=1.2" aiosqlite

# Copy source
WORKDIR /app
COPY src/ ./
COPY card/ ./card/

# Register as s6 service
COPY run.sh /etc/services.d/smart_suggestions/run
RUN chmod a+x /etc/services.d/smart_suggestions/run
