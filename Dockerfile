# 1. Base Image
FROM python:3.9-slim

# 2. Install System Dependencies
# REMOVED: libgconf-2-4 (caused the crash)
# ADDED: libnss3 (required for modern Chrome)
RUN apt-get update && apt-get install -y \
    wget \
    gnupg \
    unzip \
    xvfb \
    libxi6 \
    libnss3 \
    default-jdk \
    && rm -rf /var/lib/apt/lists/*

# 3. Install Google Chrome Stable
RUN wget -q -O - https://dl-ssl.google.com/linux/linux_signing_key.pub | apt-key add - \
    && sh -c 'echo "deb [arch=amd64] http://dl.google.com/linux/chrome/deb/ stable main" >> /etc/apt/sources.list.d/google-chrome.list' \
    && apt-get update \
    && apt-get install -y google-chrome-stable

# 4. Set Working Directory
WORKDIR /app

# 5. Install Python Dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# 6. Copy Application Code
COPY . .

# 7. Create Assets Directory
RUN mkdir -p assets

# 8. Start the Application
CMD uvicorn main:app --host 0.0.0.0 --port ${PORT:-8000}