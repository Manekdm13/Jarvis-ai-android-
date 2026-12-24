#!/usr/bin/env node
process.stderr.write("Direct HMAC/Access egress qualification is retired. Use the isolated staging Worker workflow once it is available; do not call the Node service directly.\n");
process.exitCode = 2;
