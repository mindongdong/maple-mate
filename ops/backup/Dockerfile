# DB 백업 예약 서비스와 복구에 쓰는 이미지 (#159). 절차는 docs/db-backup.md.
# 태그가 곧 pg_dump의 버전이다. 운영 DB보다 낮으면 뜨지 못하므로 운영과 같이 올린다.
FROM postgres:18@sha256:6ffe8a1f493d046f17c6ba72238347d9b9c63bf90d1dd385ecee394942eaf8bc

RUN apt-get update -qq && apt-get install -y -qq --no-install-recommends awscli ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && printf '[default]\ns3 =\n    addressing_style = virtual\n' > /etc/aws-config

# 체크섬: AWS가 아닌 저장소가 새 기본값을 받지 못하는 일이 있다. backup.sh가 다시 받아 직접 비교한다.
ENV AWS_CONFIG_FILE=/etc/aws-config \
    AWS_CA_BUNDLE=/etc/ssl/certs/ca-certificates.crt \
    AWS_REQUEST_CHECKSUM_CALCULATION=when_required \
    AWS_RESPONSE_CHECKSUM_VALIDATION=when_required

WORKDIR /backup
COPY backup.sh restore.sh check.sql ./
USER postgres

# DB 서버를 띄우는 원래 시작 스크립트는 쓰지 않는다
ENTRYPOINT []
CMD ["bash", "backup.sh"]
