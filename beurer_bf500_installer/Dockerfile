# Contains only the integration and a copy script. Nothing is downloaded at runtime.
FROM alpine:3.20
COPY beurer_bf500/ /integration/beurer_bf500/
COPY run.sh /run.sh
RUN chmod 0755 /run.sh
CMD ["/run.sh"]
