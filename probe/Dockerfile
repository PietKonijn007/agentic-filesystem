FROM public.ecr.aws/amazonlinux/amazonlinux:2023
RUN dnf install -y nfs-utils python3 && dnf clean all
WORKDIR /app
COPY server.py fileops.py ./
# Root is needed to mount. File operations run as uid 1000 (see server.py).
USER 0
EXPOSE 8080
CMD ["python3", "-u", "server.py"]
