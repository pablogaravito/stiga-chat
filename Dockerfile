# We use a slim Python base image — full python:3.11 is ~900MB,
# slim is ~130MB. "Slim" just strips docs, tests, and unused locale data.
FROM python:3.11-slim

# Set the working directory inside the container.
# All subsequent COPY and RUN commands are relative to this path.
WORKDIR /app

# Copy requirements first — before the app code.
# Docker builds images in layers. If requirements.txt hasn't changed,
# Docker reuses the cached pip install layer and skips re-downloading
# packages on every rebuild. This makes rebuilds after code edits fast.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Now copy the app code. This layer rebuilds on any code change,
# but since pip install is above it and cached, that's instant.
COPY app/ .

# Document which port the app listens on.
# EXPOSE is informational only — it doesn't actually publish the port.
# The actual publishing happens in docker-compose.yml with "ports:".
EXPOSE 5000

# The command to run when the container starts.
# Using python directly (not flask run) because flask run is for
# development only and doesn't set host/port from our app.run() call.
CMD ["python", "app.py"]