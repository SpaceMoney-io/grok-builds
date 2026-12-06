FROM python:3.12-slim

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
COPY adapters ./adapters
RUN pip install --no-cache-dir .
EXPOSE 8080
CMD ["python", "-m", "enterprise_librarian"]
