#!/bin/sh
# Makes a throw-away certificate authority, so local connections are checked the way office ones are.
set -e
cd /certs
[ -f done ] && exit 0
openssl req -x509 -newkey rsa:2048 -nodes -days 825 -keyout ca.key -out ca.pem -subj "/CN=Local test CA" \
  -addext "keyUsage=critical,keyCertSign,cRLSign" 2>/dev/null
for name in trino ldap source-db; do
  openssl req -newkey rsa:2048 -nodes -keyout $name.key -out $name.csr -subj "/CN=$name" 2>/dev/null
  printf 'subjectAltName=DNS:%s\nextendedKeyUsage=serverAuth\nauthorityKeyIdentifier=keyid\n' $name >ext
  openssl x509 -req -in $name.csr -CA ca.pem -CAkey ca.key -CAcreateserial -days 825 -extfile ext -out $name.crt 2>/dev/null
done
mkdir -p ldap && mv ldap.key ldap.crt ldap/ && cp ca.pem ldap/ca.crt
cat trino.key trino.crt >trino.pem
chown 70:70 source-db.key && chmod 600 source-db.key # the postgres user in the alpine image
chown 1000 trino.pem && chmod 600 trino.pem
rm -f ./*.csr ext ca.key ca.srl trino.key
touch done
