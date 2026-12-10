FROM golang:1.25-alpine AS build
WORKDIR /src
COPY go.mod ./
COPY . .
RUN CGO_ENABLED=0 go build -trimpath -o /finlex-api ./cmd/api
FROM alpine:3.22
RUN adduser -D -u 10001 finlex
USER finlex
COPY --from=build /finlex-api /usr/local/bin/finlex-api
EXPOSE 8080
ENTRYPOINT ["finlex-api"]
