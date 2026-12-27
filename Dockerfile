FROM python:3.13-slim
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app app
ENV DATA_DIR=/data
EXPOSE 8000 8443
CMD ["python","-m","app.serve"]
