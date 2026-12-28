# Stands in for Active Directory (tickets) and ONTAP (files). For local tests only.
FROM public.ecr.aws/amazonlinux/amazonlinux:2023@sha256:9e9af0f7601231ecd771b27e649d6a6e857f3b527d269950c648cc5eaf4cfa1f
RUN dnf install -y krb5-server krb5-workstation nfs-utils gssproxy shadow-utils procps-ng && dnf clean all
COPY krb5.conf /etc/krb5.conf
COPY server.sh /server.sh
CMD ["bash", "/server.sh"]
