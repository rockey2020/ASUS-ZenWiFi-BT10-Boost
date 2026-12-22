/* Private helpers for config.c. The router creates credentials locally.
 * No client-provided certificate path, private key or command is accepted. */
#ifndef BT10_SERVER_KEYS_H
#define BT10_SERVER_KEYS_H
#include <stdint.h>
#include <openssl/evp.h>
#include <openssl/pem.h>
#include <openssl/rand.h>
#include <openssl/x509v3.h>

static int srv_key_put(Json *item, const char *name, const char *value)
{
	Json *v=json_object_new_string(value);
	if (!v) return 0;
	json_object_object_add(item,name,v);
	return get(item,name)==v;
}

/* 32 bytes encoded in unpadded base64url. */
static void srv_encode(char out[45], const unsigned char in[32])
{
	EVP_EncodeBlock((unsigned char *)out,in,32);
	out[43]=0;
	for (char *p=out; *p; ++p) {
		if (*p=='+') *p='-';
		if (*p=='/') *p='_';
	}
}

static int srv_secret_ok(Json *item, const char *name, unsigned char raw[33])
{
	char b64[45], canonical[45];
	const char *s=str(item,name);
	if (!text_ok(get(item,name),43) || strlen(s)!=43) return 0;
	for (int i=0; i<43; ++i)
		b64[i]=s[i]=='-' ? '+' : s[i]=='_' ? '/' : s[i];
	b64[43]='=';
	b64[44]=0;
	if (EVP_DecodeBlock(raw,(unsigned char *)b64,44)!=33) return 0;
	srv_encode(canonical,raw);
	return !strcmp(canonical,s);
}

static int srv_uuid(Json *item)
{
	unsigned char bytes[16];
	char uuid[37];
	if (RAND_bytes(bytes,sizeof(bytes))!=1) return 0;
	bytes[6]=(bytes[6]&15)|0x40;
	bytes[8]=(bytes[8]&63)|0x80;
	char *p=uuid;
	for (int i=0; i<16; ++i) {
		if (i==4 || i==6 || i==8 || i==10) *p++='-';
		p+=sprintf(p,"%02x",bytes[i]);
	}
	return srv_key_put(item,"uuid",uuid);
}

static int srv_uuid_ok(Json *item)
{
	const char *s=str(item,"uuid");
	if (!text_ok(get(item,"uuid"),36) || strlen(s)!=36 || s[14]!='4' ||
	    !strchr("89ab",s[19])) return 0;
	for (int i=0; i<36; ++i) {
		if (i==8 || i==13 || i==18 || i==23) {
			if (s[i]!='-') return 0;
		} else if (!isxdigit((unsigned char)s[i])) return 0;
	}
	return 1;
}

static EVP_PKEY *srv_new_key(int algorithm)
{
	EVP_PKEY *key=NULL;
	EVP_PKEY_CTX *ctx=EVP_PKEY_CTX_new_id(algorithm,NULL);
	if (!ctx || EVP_PKEY_keygen_init(ctx)<=0 ||
	    (algorithm==EVP_PKEY_EC && EVP_PKEY_CTX_set_ec_paramgen_curve_nid(ctx,NID_X9_62_prime256v1)<=0) ||
	    EVP_PKEY_keygen(ctx,&key)<=0) {
		EVP_PKEY_free(key);
		key=NULL;
	}
	EVP_PKEY_CTX_free(ctx);
	return key;
}

static int srv_reality(Json *item)
{
	unsigned char priv[32],pub[32],sid[8];
	size_t npriv=sizeof(priv), npub=sizeof(pub);
	char secret[45], public_key[45], short_id[17];
	EVP_PKEY *key=srv_new_key(EVP_PKEY_X25519);
	int ok=key && EVP_PKEY_get_raw_private_key(key,priv,&npriv)>0 && npriv==32 &&
		EVP_PKEY_get_raw_public_key(key,pub,&npub)>0 && npub==32 &&
		RAND_bytes(sid,sizeof(sid))==1;
	EVP_PKEY_free(key);
	if (ok) {
		srv_encode(secret,priv);
		srv_encode(public_key,pub);
		for (int i=0; i<8; ++i) sprintf(short_id+i*2,"%02x",sid[i]);
		ok=srv_key_put(item,"private_key",secret) && srv_key_put(item,"public_key",public_key) &&
			srv_key_put(item,"short_id",short_id);
	}
	OPENSSL_cleanse(priv,sizeof(priv));
	OPENSSL_cleanse(secret,sizeof(secret));
	return ok;
}

static int srv_reality_ok(Json *item)
{
	unsigned char priv[33],pub[32];
	char encoded[45];
	size_t len=sizeof(pub);
	const char *sid=str(item,"short_id");
	if (!text_ok(get(item,"short_id"),16) || strlen(sid)!=16 ||
	    strspn(sid,"0123456789abcdef")!=16 || !text_ok(get(item,"public_key"),43)) return 0;
	EVP_PKEY *key=srv_secret_ok(item,"private_key",priv) ?
		EVP_PKEY_new_raw_private_key(EVP_PKEY_X25519,NULL,priv,32) : NULL;
	OPENSSL_cleanse(priv,sizeof(priv));
	int ok=key && EVP_PKEY_get_raw_public_key(key,pub,&len)>0 && len==32;
	EVP_PKEY_free(key);
	if (!ok) return 0;
	srv_encode(encoded,pub);
	return !strcmp(encoded,str(item,"public_key"));
}

/* sing-box pins the DER SubjectPublicKeyInfo; Hysteria links pin the DER
 * certificate. These two SHA-256 digests are intentionally distinct. */
static int srv_pins(X509 *cert, char pin[45], char fingerprint[96])
{
	unsigned char hash[EVP_MAX_MD_SIZE];
	unsigned len;
	unsigned char *spki=NULL;
	int bytes=i2d_PUBKEY(X509_get0_pubkey(cert),&spki);
	int ok=bytes>0 && EVP_Digest(spki,bytes,hash,&len,EVP_sha256(),NULL)==1 && len==32;
	OPENSSL_free(spki);
	if (!ok) return 0;
	EVP_EncodeBlock((unsigned char *)pin,hash,32);
	if (X509_digest(cert,EVP_sha256(),hash,&len)!=1 || len!=32) return 0;
	for (int i=0; i<32; ++i)
		sprintf(fingerprint+3*i,"%02X%s",hash[i],i==31 ? "" : ":");
	return 1;
}

static int srv_ext(X509 *cert, int nid, const char *value)
{
	X509_EXTENSION *ext=X509V3_EXT_conf_nid(NULL,NULL,nid,value);
	int ok=ext && X509_add_ext(cert,ext,-1)==1;
	X509_EXTENSION_free(ext);
	return ok;
}

/* A change of LAN address needs a new SAN and leaf fingerprint, but the
 * validated private key and corresponding SPKI pin still identify this peer.
 * Explicit resets and changes of WAN host always use a fresh key. */
static int srv_tls(Json *item, int renew)
{
	const char *addr=str(item,"host");
	struct in6_addr ip;
	int literal=inet_pton(AF_INET,addr,&ip)==1 || inet_pton(AF_INET6,addr,&ip)==1;
	char san[264],pin[45],fingerprint[96];
	/* Do not let an input inject a second name or OpenSSL config directive. */
	if (!text_ok(get(item,"host"),253) || !*addr) return 0;
	if (!literal) for (const char *p=addr; *p; ++p)
		if (!isalnum((unsigned char)*p) && *p!='.' && *p!='-') return 0;
	snprintf(san,sizeof(san),"%s:%s",literal ? "IP" : "DNS",addr);
	uint64_t serial;
	BIO *old=renew ? BIO_new_mem_buf(str(item,"key"),-1) : NULL;
	EVP_PKEY *key=renew ? (old ? PEM_read_bio_PrivateKey(old,NULL,NULL,"") : NULL)
	                   : srv_new_key(EVP_PKEY_EC);
	BIO_free(old);
	X509 *cert=X509_new();
	BIO *crt=BIO_new(BIO_s_mem()), *pem=BIO_new(BIO_s_mem());
	/* A fresh router may still report the Unix epoch. Fixed UTC bounds also
	 * avoid 32-bit time_t overflow when the certificate crosses 2038. */
	int ok=key && cert && crt && pem && RAND_bytes((unsigned char *)&serial,sizeof(serial))==1 &&
		X509_set_version(cert,2) && ASN1_INTEGER_set_uint64(X509_get_serialNumber(cert),serial|1) &&
		ASN1_TIME_set_string_X509(X509_getm_notBefore(cert),"250101000000Z") &&
		ASN1_TIME_set_string_X509(X509_getm_notAfter(cert),"450101000000Z") &&
		X509_NAME_add_entry_by_txt(X509_get_subject_name(cert),"CN",MBSTRING_ASC,
			(const unsigned char *)"BT10 sing-box",-1,-1,0) &&
		X509_set_issuer_name(cert,X509_get_subject_name(cert)) && X509_set_pubkey(cert,key) &&
		srv_ext(cert,NID_basic_constraints,"critical,CA:FALSE") &&
		srv_ext(cert,NID_key_usage,"critical,digitalSignature") &&
		srv_ext(cert,NID_ext_key_usage,"serverAuth") && srv_ext(cert,NID_subject_alt_name,san) &&
		X509_sign(cert,key,EVP_sha256())>0 && srv_pins(cert,pin,fingerprint) &&
		(!renew || !strcmp(pin,str(item,"pin"))) &&
		PEM_write_bio_X509(crt,cert) &&
		PEM_write_bio_PrivateKey(pem,key,NULL,NULL,0,NULL,NULL);
	if (ok) {
		char *c,*k;
		long nc=BIO_get_mem_data(crt,&c), nk=BIO_get_mem_data(pem,&k);
		ok=nc>0 && nk>0 && BIO_write(crt,"",1)==1 && BIO_write(pem,"",1)==1;
		if (ok) {
			BIO_get_mem_data(crt,&c);
			BIO_get_mem_data(pem,&k);
			ok=srv_key_put(item,"certificate",c) && srv_key_put(item,"key",k) &&
				srv_key_put(item,"pin",pin) && srv_key_put(item,"fingerprint",fingerprint);
			OPENSSL_cleanse(k,(size_t)nk);
		}
	}
	BIO_free(crt);
	BIO_free(pem);
	X509_free(cert);
	EVP_PKEY_free(key);
	return ok;
}

static int srv_pem_ok(Json *item, const char *name, const char *start, const char *end)
{
	const char *p=str(item,name);
	size_t n=strlen(p), a=strlen(start), b=strlen(end);
	if (n<a+b+1 || n>2048 || n!=(size_t)json_object_get_string_len(get(item,name)) ||
	    strncmp(p,start,a) || strcmp(p+n-b,end)) return 0;
	return strspn(p+a,"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/=\n")==n-a-b;
}

static int srv_tls_ok(Json *item)
{
	const char *addr=str(item,"host");
	struct in6_addr ip;
	int literal=inet_pton(AF_INET,addr,&ip)==1 || inet_pton(AF_INET6,addr,&ip)==1;
	if (!*addr || !text_ok(get(item,"host"),253) ||
	    !srv_pem_ok(item,"certificate","-----BEGIN CERTIFICATE-----\n","-----END CERTIFICATE-----\n") ||
	    !srv_pem_ok(item,"key","-----BEGIN PRIVATE KEY-----\n","-----END PRIVATE KEY-----\n") ||
	    !text_ok(get(item,"pin"),44) || !text_ok(get(item,"fingerprint"),95)) return 0;
	BIO *crt=BIO_new_mem_buf(str(item,"certificate"),-1), *pem=BIO_new_mem_buf(str(item,"key"),-1);
	X509 *cert=crt ? PEM_read_bio_X509(crt,NULL,NULL,NULL) : NULL;
	EVP_PKEY *key=pem ? PEM_read_bio_PrivateKey(pem,NULL,NULL,"") : NULL;
	/* X509_check_private_key only compares public components. Check that the
	 * private scalar is valid and matches the stored EC point as well. */
	EVP_PKEY_CTX *ctx=key ? EVP_PKEY_CTX_new(key,NULL) : NULL;
	char pin[45],fingerprint[96];
	int ok=cert && ctx && EVP_PKEY_base_id(key)==EVP_PKEY_EC && EVP_PKEY_bits(key)==256 &&
		EVP_PKEY_check(ctx)==1 &&
		X509_check_private_key(cert,key)==1 && X509_verify(cert,key)==1 &&
		(literal ? X509_check_ip_asc(cert,addr,0) :
		 X509_check_host(cert,addr,0,X509_CHECK_FLAG_NEVER_CHECK_SUBJECT|X509_CHECK_FLAG_NO_WILDCARDS,NULL))==1 &&
		srv_pins(cert,pin,fingerprint) && !strcmp(pin,str(item,"pin")) &&
		!strcmp(fingerprint,str(item,"fingerprint"));
	EVP_PKEY_CTX_free(ctx);
	EVP_PKEY_free(key);
	X509_free(cert);
	BIO_free(pem);
	BIO_free(crt);
	return ok;
}

static int srv_material_ok(Json *item)
{
	const char *type=str(item,"type");
	if (!strcmp(type,"reality")) return srv_uuid_ok(item) && srv_reality_ok(item);
	if (!strcmp(type,"ws")) return srv_uuid_ok(item) && srv_tls_ok(item);
	if (strcmp(type,"hysteria2")) return 0;
	unsigned char raw[33];
	int ok=srv_secret_ok(item,"password",raw);
	OPENSSL_cleanse(raw,sizeof(raw));
	return ok && srv_tls_ok(item);
}

static int srv_generate(Json *item)
{
	const char *type=str(item,"type");
	if (!strcmp(type,"reality")) return srv_uuid(item) && srv_reality(item);
	if (!strcmp(type,"ws")) return srv_uuid(item) && srv_tls(item,0);
	if (strcmp(type,"hysteria2")) return 0;
	char encoded[45];
	unsigned char raw[32];
	if (RAND_bytes(raw,sizeof(raw))!=1) return 0;
	srv_encode(encoded,raw);
	int ok=srv_key_put(item,"password",encoded);
	OPENSSL_cleanse(encoded,sizeof(encoded));
	OPENSSL_cleanse(raw,sizeof(raw));
	return ok && srv_tls(item,0);
}
#endif
