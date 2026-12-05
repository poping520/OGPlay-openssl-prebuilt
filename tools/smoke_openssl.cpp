// 离线 TLS 消费测试；仅使用 SDK 的公共头文件和系统 C/C++ 接口。
#include <openssl/ssl.h>
#include <openssl/err.h>
#include <openssl/x509v3.h>
#include <openssl/provider.h>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <memory>
#include <string>
#include <vector>
#if defined(_WIN32)
#include <openssl/conf.h>
#include <io.h>
#else
#include <fcntl.h>
#include <unistd.h>

// 静态链接的 BIO 文件后端引用本程序的 fopen/fopen64；不依赖追踪器或设备 root。
// 以 open + fdopen 转发，统计显式初始化期间的一切 stdio 文件打开操作。
static bool observing_init = false;
static unsigned init_file_opens = 0;
static unsigned file_opens = 0;

static FILE* observed_fopen(const char* path, const char* mode) {
    ++file_opens;
    if (observing_init) ++init_file_opens;
    int flags =
        mode[0] == 'r' ? O_RDONLY : (mode[0] == 'w' ? O_WRONLY | O_CREAT | O_TRUNC : O_WRONLY | O_CREAT | O_APPEND);
    if (std::strchr(mode, '+')) flags = (flags & ~O_ACCMODE) | O_RDWR;
    int fd = ::open(path, flags, 0666);
    if (fd < 0) return nullptr;
    FILE* f = ::fdopen(fd, mode);
    if (!f) ::close(fd);
    return f;
}

extern "C" FILE* fopen(const char* path, const char* mode) {
    return observed_fopen(path, mode);
}
#if defined(__ANDROID__) || defined(__linux__)
extern "C" FILE* fopen64(const char* path, const char* mode) {
    return observed_fopen(path, mode);
}
#endif

#endif

[[noreturn]] static void fail(const char* message) {
    std::fprintf(stderr, "失败：%s\n", message);
    ERR_print_errors_fp(stderr);
    std::exit(1);
}

static void check(bool ok, const char* message) {
    if (!ok) fail(message);
}
template <class T, auto Free>
using Owner = std::unique_ptr<T, decltype(Free)>;
using Context = Owner<SSL_CTX, SSL_CTX_free>;
using Certificate = Owner<X509, X509_free>;
using Key = Owner<EVP_PKEY, EVP_PKEY_free>;
using Session = Owner<SSL_SESSION, SSL_SESSION_free>;
static int sni_calls = 0;

static int on_sni(SSL* ssl, int*, void*) {
    const char* name = SSL_get_servername(ssl, TLSEXT_NAMETYPE_host_name);
    if (!name || std::strcmp(name, "ogplay.invalid")) return SSL_TLSEXT_ERR_ALERT_FATAL;
    ++sni_calls;
    return SSL_TLSEXT_ERR_OK;
}

static bool retry(SSL* ssl, int ret) {
    int error = SSL_get_error(ssl, ret);
    return error == SSL_ERROR_WANT_READ || error == SSL_ERROR_WANT_WRITE;
}

struct Pair {
    SSL* client;
    SSL* server;

    Pair(SSL_CTX* c, SSL_CTX* s, SSL_SESSION* session = nullptr) : client(SSL_new(c)), server(SSL_new(s)) {
        check(client && server, "创建 TLS 连接");
        BIO* cb = nullptr;
        BIO* sb = nullptr;
        check(BIO_new_bio_pair(&cb, 0, &sb, 0) == 1, "创建 BIO pair");
        SSL_set_bio(client, cb, cb);
        SSL_set_bio(server, sb, sb);
        SSL_set_connect_state(client);
        SSL_set_accept_state(server);
        check(SSL_set_tlsext_host_name(client, "ogplay.invalid") == 1, "设置 SNI");
        if (session) check(SSL_set_session(client, session) == 1, "设置复用会话");
    }

    ~Pair() {
        // 完成 close_notify，避免 SSL_free 将未正常关闭的会话移出服务端缓存。
        SSL_shutdown(client);
        SSL_shutdown(server);
        SSL_shutdown(client);
        SSL_free(client);
        SSL_free(server);
    }

    void handshake() {
        for (int i = 0; i < 10000; ++i) {
            int c = SSL_do_handshake(client);
            if (c != 1) check(retry(client, c), "客户端握手");
            int s = SSL_do_handshake(server);
            if (s != 1) check(retry(server, s), "服务端握手");
            if (SSL_is_init_finished(client) && SSL_is_init_finished(server)) return;
        }
        fail("握手超出迭代预算");
    }

    void exchange() {
        const char text[] = "OGPlay 内存 BIO 离线往返";
        char buffer[128]{};
        check(SSL_write(client, text, sizeof(text)) == sizeof(text), "客户端写入");
        int n = SSL_read(server, buffer, sizeof(buffer));
        check(n == sizeof(text) && !std::memcmp(text, buffer, sizeof(text)), "服务端读取及内容");
        check(SSL_write(server, buffer, n) == n, "服务端回写");
        check(SSL_read(client, buffer, sizeof(buffer)) == n && !std::memcmp(text, buffer, sizeof(text)),
              "客户端读取及内容");
    }
};

static void extension(X509* cert, int nid, const char* value) {
    X509V3_CTX ctx;
    X509V3_set_ctx(&ctx, cert, cert, nullptr, nullptr, 0);
    X509_EXTENSION* ext = X509V3_EXT_conf_nid(nullptr, &ctx, nid, const_cast<char*>(value));
    check(ext && X509_add_ext(cert, ext, -1) == 1, "设置自签证书扩展");
    X509_EXTENSION_free(ext);
}

static Certificate certificate(EVP_PKEY* key) {
    Certificate cert(X509_new(), X509_free);
    check(bool(cert), "创建证书");
    check(X509_set_version(cert.get(), 2) == 1 && ASN1_INTEGER_set(X509_get_serialNumber(cert.get()), 1) == 1,
          "证书版本和序列号");
    check(X509_gmtime_adj(X509_getm_notBefore(cert.get()), -3600) &&
              X509_gmtime_adj(X509_getm_notAfter(cert.get()), 86400),
          "证书有效期");
    check(X509_set_pubkey(cert.get(), key) == 1, "证书公钥");
    X509_NAME* name = X509_get_subject_name(cert.get());
    check(X509_NAME_add_entry_by_txt(name, "CN", MBSTRING_ASC, reinterpret_cast<const unsigned char*>("ogplay.invalid"),
                                     -1, -1, 0) == 1,
          "证书主题");
    check(X509_set_issuer_name(cert.get(), name) == 1, "证书签发者");
    extension(cert.get(), NID_basic_constraints, "critical,CA:TRUE");
    extension(cert.get(), NID_key_usage, "critical,digitalSignature,keyEncipherment,keyCertSign");
    extension(cert.get(), NID_subject_alt_name, "DNS:ogplay.invalid");
    check(X509_sign(cert.get(), key, EVP_sha256()) > 0, "自签证书签名");
    return cert;
}

static void deferred_verify(SSL* ssl) {
    // 导出整个 peer chain 的 DER，然后解析为独立对象。
    STACK_OF(X509)* chain = SSL_get_peer_cert_chain(ssl);
    check(chain && sk_X509_num(chain) > 0 && SSL_get0_peer_certificate(ssl), "获取对端证书链");
    std::vector<Certificate> decoded;
    size_t bytes = 0;
    for (int i = 0; i < sk_X509_num(chain); ++i) {
        X509* cert = sk_X509_value(chain, i);
        int size = i2d_X509(cert, nullptr);
        check(size > 0, "DER 大小");
        std::vector<unsigned char> der(size);
        unsigned char* out = der.data();
        check(i2d_X509(cert, &out) == size, "导出 DER");
        bytes += der.size();
        const unsigned char* in = der.data();
        decoded.emplace_back(d2i_X509(nullptr, &in, size), X509_free);
        check(decoded.back() && in == der.data() + size, "解析独立 DER");
    }
    for (bool trust : {true, false}) {
        Owner<X509_STORE, X509_STORE_free> store(X509_STORE_new(), X509_STORE_free);
        Owner<X509_STORE_CTX, X509_STORE_CTX_free> ctx(X509_STORE_CTX_new(), X509_STORE_CTX_free);
        check(store && ctx, "创建独立验证上下文");
        if (trust) check(X509_STORE_add_cert(store.get(), decoded.back().get()) == 1, "加入自签信任锚");
        check(X509_STORE_CTX_init(ctx.get(), store.get(), decoded.front().get(), nullptr) == 1, "初始化延后验证");
        check(X509_VERIFY_PARAM_set1_host(X509_STORE_CTX_get0_param(ctx.get()), "ogplay.invalid", 0) == 1,
              "设置验证主机名");
        int result = X509_verify_cert(ctx.get());
        check(result == (trust ? 1 : 0), "信任与不信任的延后验证结果");
        if (!trust)
            check(X509_STORE_CTX_get_error(ctx.get()) == X509_V_ERR_DEPTH_ZERO_SELF_SIGNED_CERT, "不信任失败原因");
        ERR_clear_error();
    }
    std::printf("延后验证通过：DER 链 %zu 字节，信任成功、不信任失败\n", bytes);
}

static void protocol(int version, const char* cipher, X509* cert, EVP_PKEY* key, bool resume) {
    Context c(SSL_CTX_new(TLS_client_method()), SSL_CTX_free);
    Context s(SSL_CTX_new(TLS_server_method()), SSL_CTX_free);
    check(c && s, "创建 TLS 上下文");
    SSL_CTX_set_verify(c.get(), SSL_VERIFY_NONE, nullptr);
    for (SSL_CTX* ctx : {c.get(), s.get()}) {
        SSL_CTX_set_security_level(ctx, version == TLS1_VERSION ? 0 : 2);
        check(SSL_CTX_set_min_proto_version(ctx, version) == 1 && SSL_CTX_set_max_proto_version(ctx, version) == 1,
              "固定协议版本");
        if (version == TLS1_3_VERSION)
            check(SSL_CTX_set_ciphersuites(ctx, cipher) == 1, "设置 TLS 1.3 密码套件");
        else
            check(SSL_CTX_set_cipher_list(ctx, cipher) == 1, "设置密码套件");
    }
    check(SSL_CTX_use_certificate(s.get(), cert) == 1 && SSL_CTX_use_PrivateKey(s.get(), key) == 1 &&
              SSL_CTX_check_private_key(s.get()) == 1,
          "服务端身份");
    SSL_CTX_set_tlsext_servername_callback(s.get(), on_sni);
    SSL_CTX_set_session_cache_mode(s.get(), SSL_SESS_CACHE_SERVER);
    const unsigned char id[] = "ogplay";
    check(SSL_CTX_set_session_id_context(s.get(), id, sizeof(id)) == 1, "设置会话上下文");
    Session session(nullptr, SSL_SESSION_free);
    {
        Pair pair(c.get(), s.get());
        pair.handshake();
        pair.exchange();
        check(SSL_version(pair.client) == version && std::strcmp(SSL_get_cipher_name(pair.client), cipher) == 0,
              "协商协议及密码套件");
        if (version == TLS1_3_VERSION) deferred_verify(pair.client);
        if (resume) {
            // exchange 的客户端 SSL_read 已消费 TLS 1.3 NewSessionTicket。
            session.reset(SSL_get1_session(pair.client));
            check(session && SSL_SESSION_is_resumable(session.get()), "获取可复用会话");
        }
        std::printf("握手和往返通过：%s / %s\n", SSL_get_version(pair.client), SSL_get_cipher_name(pair.client));
    }
    if (resume) {
        Pair second(c.get(), s.get(), session.get());
        second.handshake();
        second.exchange();
        check(SSL_session_reused(second.client) == 1 && SSL_session_reused(second.server) == 1, "第二次连接复用会话");
        std::printf("会话复用通过：%s\n", SSL_get_version(second.client));
    }
}

int main(int argc, char** argv) {
    check(argc == 2, "需要配置文件探针路径");
#if defined(_WIN32)
    // /MD 的 stdio 经 __imp_ 导入；用合法配置对默认 SSL_CTX 的副作用观测加载。
    FILE* probe = nullptr;
    check(fopen_s(&probe, argv[1], "w") == 0 && probe, "创建 Windows 配置探针");
    std::fputs("openssl_conf = ogplay_init\n[ogplay_init]\nssl_conf = ogplay_ssl\n"
               "[ogplay_ssl]\nsystem_default = ogplay_defaults\n[ogplay_defaults]\n"
               "MinProtocol = TLSv1.3\nCipherString = AES256-SHA:@SECLEVEL=5\n", probe);
    std::fclose(probe);
    check(_putenv_s("OPENSSL_CONF", argv[1]) == 0, "设置配置探针环境");
    check(OPENSSL_init_ssl(0, nullptr) == 1, "首次显式初始化 SSL");
    check(ERR_peek_error() == 0, "初始化没有配置错误");
    {
        Context ctx(SSL_CTX_new(TLS_client_method()), SSL_CTX_free);
        check(ctx && SSL_CTX_get_min_proto_version(ctx.get()) == 0 &&
                     SSL_CTX_get_security_level(ctx.get()) == 2, "配置不得改变默认 TLS 策略");
    }
    std::printf("Windows 配置副作用检查通过：默认最低协议及安全级别未改变\n");
#else
    // 首次 OpenSSL 调用就是显式初始化，随后用 BIO_new_file 自证探针有效。
    FILE* probe = observed_fopen(argv[1], "w");
    check(probe, "创建配置探针");
    std::fputs("openssl_conf = broken\n[broken]\nunknown_module = forbidden\n", probe);
    std::fclose(probe);
    check(setenv("OPENSSL_CONF", argv[1], 1) == 0, "设置配置探针环境");
    observing_init = true;
    check(OPENSSL_init_ssl(0, nullptr) == 1, "显式初始化 SSL");
    observing_init = false;
    check(init_file_opens == 0, "初始化不得打开配置文件");
    check(ERR_peek_error() == 0, "初始化没有配置错误");
    unsigned before = file_opens;
    BIO* file = BIO_new_file(argv[1], "r");
    check(file && file_opens > before, "文件打开探针生效");
    BIO_free(file);
    unsigned after_probe = file_opens;
    std::printf("初始化配置读取检查通过：文件打开次数 %u，BIO 文件后端探针已自证\n", init_file_opens);
#endif
    Key key(EVP_PKEY_Q_keygen(nullptr, nullptr, "RSA", size_t(2048)), EVP_PKEY_free);
    check(bool(key), "EVP_PKEY_Q_keygen 生成 RSA 密钥");
    auto cert = certificate(key.get());
    protocol(TLS1_3_VERSION, "TLS_AES_128_GCM_SHA256", cert.get(), key.get(), true);
    protocol(TLS1_2_VERSION, "ECDHE-RSA-AES128-GCM-SHA256", cert.get(), key.get(), true);
    protocol(TLS1_2_VERSION, "ECDHE-RSA-CHACHA20-POLY1305", cert.get(), key.get(), false);
    protocol(TLS1_VERSION, "ECDHE-RSA-AES128-SHA", cert.get(), key.get(), false);
    check(sni_calls >= 6, "所有连接的 SNI 回调");
    check(!OSSL_PROVIDER_load(nullptr, "不存在的外部模块"), "外部模块不可加载");
    ERR_clear_error();
#if defined(_WIN32)
    {
        Context ctx(SSL_CTX_new(TLS_client_method()), SSL_CTX_free);
        check(ctx && SSL_CTX_get_min_proto_version(ctx.get()) == 0 &&
                     SSL_CTX_get_security_level(ctx.get()) == 2, "TLS 运行期间配置不得自动生效");
    }
    // 正向自证：同一个文件主动加载后确实改变默认策略，避免无效探针假通过。
    check(CONF_modules_load_file(argv[1], nullptr, 0) == 1, "主动加载合法配置探针");
    {
        Context ctx(SSL_CTX_new(TLS_client_method()), SSL_CTX_free);
        check(ctx && SSL_CTX_get_min_proto_version(ctx.get()) == TLS1_3_VERSION &&
                     SSL_CTX_get_security_level(ctx.get()) == 5, "配置副作用探针必须有效");
    }
    check(ERR_peek_error() == 0, "配置探针正向自证没有错误");
    std::printf("Windows 配置探针正向自证通过：主动加载后最低协议 TLS 1.3、安全级别 5\n");
#else
    check(file_opens == after_probe, "TLS 运行期间不得自动打开配置文件");
#endif
    std::printf("全部离线冒烟测试通过，SNI 回调 %d 次\n", sni_calls);
#if defined(_WIN32)
    _unlink(argv[1]);
#else
    unlink(argv[1]);
#endif
    return 0;
}
