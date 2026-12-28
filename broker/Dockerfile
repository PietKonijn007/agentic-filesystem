# The ticket service for local tests. The signer of test tokens (fake_entra.py) is not in this image.
FROM public.ecr.aws/amazonlinux/amazonlinux:2023@sha256:9e9af0f7601231ecd771b27e649d6a6e857f3b527d269950c648cc5eaf4cfa1f
RUN dnf install -y krb5-workstation python3.12 python3.12-pip && dnf clean all
WORKDIR /app
COPY requirements.txt ./
RUN python3.12 -m pip install --no-cache-dir --only-binary :all: -r requirements.txt
COPY ticket_service.py server.py ./
USER 1500
CMD ["python3.12", "-u", "server.py"]
