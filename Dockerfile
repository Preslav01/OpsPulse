FROM python:3.13-slim
WORKDIR /app
COPY opspulse/ ./opspulse/
USER 65532:65532
EXPOSE 9108
ENTRYPOINT ["python", "-m", "opspulse"]
CMD ["serve", "/config/checks.toml", "--host", "0.0.0.0"]
