FROM python:3.13-slim
# avläsning av kvitton sker lokalt
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-swe tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app app
ENV DATA_DIR=/data
EXPOSE 8000 8443
CMD ["python","-m","app.serve"]
