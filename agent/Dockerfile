# Pinned by digest, so that a rebuild gives the same base. Renew it regularly for security updates.
FROM public.ecr.aws/amazonlinux/amazonlinux:2023@sha256:9e9af0f7601231ecd771b27e649d6a6e857f3b527d269950c648cc5eaf4cfa1f
RUN dnf install -y nfs-utils python3.12 python3.12-pip && dnf clean all
WORKDIR /app
# All packages with their hashes. To renew: uv pip compile agent/requirements.in --generate-hashes (see README)
COPY requirements.txt ./
RUN python3.12 -m pip install --no-cache-dir --require-hashes --only-binary :all: -r requirements.txt
COPY *.py ./
# Root is needed to mount. Agents and file operations run as uid 1000 (see server.py).
USER 0
EXPOSE 8080
CMD ["python3.12", "-u", "server.py"]
