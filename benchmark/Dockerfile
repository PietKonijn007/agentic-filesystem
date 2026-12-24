FROM public.ecr.aws/amazonlinux/amazonlinux:2023
RUN dnf install -y nfs-utils python3.12 python3.12-pip && dnf clean all
WORKDIR /app
COPY requirements.txt ./
RUN python3.12 -m pip install --no-cache-dir -r requirements.txt
COPY *.py ./
# Root is needed to mount. main.py then switches to uid 1000 before it serves requests.
USER 0
EXPOSE 8000 8080
CMD ["python3.12", "-u", "main.py"]
