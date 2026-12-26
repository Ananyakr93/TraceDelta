FROM golang:1.23.12-bookworm AS build
WORKDIR /src
COPY go.mod go.sum ./
RUN go mod download
COPY main.go .
RUN CGO_ENABLED=0 go build -trimpath -ldflags="-s -w" -o /fixture .
FROM debian:bookworm-slim
RUN useradd -m -u 10001 fixture && mkdir -p /data && chown fixture:fixture /data
USER fixture
COPY --from=build /fixture /usr/local/bin/fixture
ENTRYPOINT ["fixture"]
