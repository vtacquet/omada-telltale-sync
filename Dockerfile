FROM python:3.13-alpine
LABEL org.opencontainers.image.authors="Vincent Tacquet <vincent.tacquet@gmail.com>"
LABEL org.opencontainers.image.source="https://github.com/vtacquet/omada-telltale-sync"
RUN pip install --no-cache-dir requests==2.32.3
COPY sync.py /sync.py
CMD ["python", "-u", "/sync.py"]
