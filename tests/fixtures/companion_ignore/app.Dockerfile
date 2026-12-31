FROM alpine
COPY secrets/token.txt /token.txt
COPY public/index.html /index.html
