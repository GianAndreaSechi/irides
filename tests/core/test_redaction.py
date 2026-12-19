import pytest

from irides_core.security.redaction import redact_secrets


@pytest.mark.parametrize(
    "text,secret",
    [
        ("DB_PASSWORD=hunter2", "hunter2"),
        ("db.password = hunter2", "hunter2"),
        ("MY_SECRET_KEY: \"two words here\"", "two words"),
        ('{"password": "abc def ghi", "user": "x"}', "abc def"),
        ("{'api_key': 'abc123xyz'}", "abc123xyz"),
        ("aws_access_key_id = AKIA_not_really_but_value1", "AKIA_not_really"),
        ("clientCredential: s3cr3tvalue", "s3cr3tvalue"),
        ("private-key: abcdef123456", "abcdef123456"),
        ("Authorization: Basic dXNlcjpwYXNzd29yZA==", "dXNlcjpwYXNzd29yZA"),
        ("Authorization: Bearer abcdefghijkl12345", "abcdefghijkl12345"),
        ("jwt=eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abc_DEF-123", "eyJzdWIi"),
        ("key AKIAABCDEFGHIJKLMNOP end", "AKIAABCDEFGHIJKLMNOP"),
        ("key ASIAABCDEFGHIJKLMNOP end", "ASIAABCDEFGHIJKLMNOP"),
        ("slack xoxb-1234-abcd-EFGH", "xoxb-1234"),
        ("slack xoxp-1234-abcd-EFGH", "xoxp-1234"),
        ("google AIza" + "a" * 35, "AIzaaaaa"),
        ("stripe sk_live_abcdefghij1234", "sk_live_abcdefghij1234"),
        ("stripe rk_test_abcdefghij1234", "rk_test_abcdefghij1234"),
        ("gh ghp_" + "a" * 25, "ghp_aaaa"),
        ("gh ghs_" + "b" * 25, "ghs_bbbb"),
        ("gh github_pat_11ABC_def123xyz", "github_pat_11ABC"),
        ("postgres://u:p@ss@word@db.host:5432/x", "p@ss@word"),
        ("mysql://root:secret@localhost/db", "secret"),
        ("-----BEGIN RSA PRIVATE KEY-----\nMIIabcdef\nghijkl\n-----END RSA PRIVATE KEY-----", "MIIabcdef"),
        ("-----BEGIN PRIVATE KEY-----\ntruncated-no-end-marker", "truncated-no-end"),
    ],
)
def test_secrets_are_masked(text, secret):
    assert secret not in redact_secrets(text)


def test_pem_block_masked_but_line_count_preserved():
    text = "a = 1\n-----BEGIN EC PRIVATE KEY-----\nAAA\nBBB\n-----END EC PRIVATE KEY-----\nb = 2\n"
    out = redact_secrets(text)
    assert "AAA" not in out and out.count("\n") == text.count("\n")
    assert out.splitlines()[0] == "a = 1" and out.splitlines()[-1] == "b = 2"


def test_uri_credentials_do_not_swallow_following_text():
    out = redact_secrets('see a@b.com and "postgres://u:pw@h/db", other@x.com')
    assert "a@b.com" in out and "other@x.com" in out and "pw" not in out and "@h/db" in out


@pytest.mark.parametrize(
    "text",
    [
        "password_field = models.CharField(max_length=10)",
        "def f(token_type, password_field):",
        "token_type",
        "password: str = ''",
        'secret = os.environ["APP_SECRET"]',
        'password=os.getenv("PW")',
        "password = ${DB_PASS}",
        "password = null",
        "email = a@b.com",
    ],
)
def test_normal_code_is_not_mangled(text):
    assert redact_secrets(text) == text


def test_prism_security_reexports_core_redaction():
    from irides_prism.security import redact_secrets as prism_redact

    assert prism_redact is redact_secrets


# ---- batch 3: ReDoS bounds, new keywords/tokens ----------------------------------------------------------------
import time

_N = 512 * 1024


@pytest.mark.parametrize(
    "name,payload",
    [
        ("a", "a" * _N),
        ("token_", "token_" * (_N // 6)),
        ("uri", "a://u:@@@" * (_N // 9)),
        ("uri_at", "a://:" + "@" * _N),
        ("long_lines", ("token_" * 600 + "\n") * (_N // 3600)),
        ("long_value", "password=" + "x" * _N),
        ("long_quoted_lines", ('password = "' + "y" * 3000 + "\n") * (_N // 3000)),
        ("equals", "a=" * (_N // 2)),
        ("bearer", "Bearer " * (_N // 7)),
        ("pem", "-----BEGIN PRIVATE KEY-----" * (_N // 28)),
        ("digest", "a: Digest " * (_N // 10)),
        ("pass", "pass" * (_N // 4)),
        ("dots", "a." * (_N // 2) + "password=1"),
        ("quotes", 'password="' * (_N // 10)),
    ],
)
def test_adversarial_inputs_are_fast(name, payload):
    start = time.perf_counter()
    redact_secrets(payload)
    assert time.perf_counter() - start < 1.0, name


def test_overlong_lines_are_truncated_never_passed_through():
    secret_tail = "A" * 5000 + " password=hunter2hunter2"
    out = redact_secrets("ok = 1\n" + secret_tail + "\nnext = 2")
    assert "hunter2" not in out and out.count("\n") == 2
    assert out.splitlines()[0] == "ok = 1" and out.splitlines()[-1] == "next = 2"
    assert len(out.splitlines()[1]) < 4200
    # a secret value longer than the bounded window is masked to the end of the line
    assert "S" * 600 not in redact_secrets("password=" + "S" * 600)


@pytest.mark.parametrize(
    "text,secret",
    [
        ("redis://:pw0rd@host:6379/0", "pw0rd"),
        ("redis://:pa@ss@cache:6379/0", "pa@ss"),
        ("DB_PASS=abc12345", "abc12345"),
        ("PGPASS: 'x y z'", "x y z"),
        ("passphrase=hunter22", "hunter22"),
        ("AccountKey=abcDEF123+/==;EndpointSuffix=core", "abcDEF123"),
        ("SharedAccessSignature=sv=2020&sig=abcdef123456", "abcdef123456"),
        ("https://acct.blob.core.windows.net/c?sv=1&sig=abcdefghij%3D&se=2", "abcdefghij"),
        ("SAS_TOKEN=sv=2020-aaaa", "2020-aaaa"),
        ("X-Auth: Token abcdefghijklmn", "abcdefghijklmn"),
        ("Proxy-Authorization: Basic dXNlcjpwYXNz", "dXNlcjpwYXNz"),
        ("Authorization: Digest username=\"bob\", response=\"deadbeef0000\"", "deadbeef0000"),
        ("https://hooks.slack.com/services/T000/B000/XXXXXXXXXXXX", "XXXXXXXXXXXX"),
        ("hf_" + "a" * 30, "aaaaaaaaaa"),
        ("npm_" + "b" * 30, "bbbbbbbbbb"),
        ('connection_string = "Server=a;Password=b c"', "b c"),
        ("auth_token: abcdef12", "abcdef12"),
        ("-----BEGIN ENCRYPTED PRIVATE KEY-----\nQQQQ\n-----END ENCRYPTED PRIVATE KEY-----", "QQQQ"),
        ("-----BEGIN PRIVATE KEY BLOCK-----\nWWWW\n-----END PRIVATE KEY BLOCK-----", "WWWW"),
    ],
)
def test_additional_secrets_are_masked(text, secret):
    assert secret not in redact_secrets(text)


@pytest.mark.parametrize(
    "text",
    ["passenger_count = 5", 'author = "Bob"', "authorize(user)", "session = Session()", "password_field = models.CharField(max_length=3)",
     'password=os.getenv("X")', "x = a == b", "https://example.com/a?b=1"],
)
def test_new_keywords_do_not_mangle_normal_code(text):
    assert redact_secrets(text) == text


def test_unquoted_multi_word_value_is_fully_masked():
    out = redact_secrets("password: correct horse battery staple")
    assert out == "password: ***"
    assert "horse" not in out and "staple" not in out


def test_unquoted_value_ends_at_comment_or_next_pair():
    assert redact_secrets("password=abc def # keep me") == "password=*** # keep me"
    assert redact_secrets("x password: abc def, user: bob") == "x password: ***, user: bob"
    assert redact_secrets("connect(host=h, password=pw, dbname=x)") == "connect(host=h, password=***, dbname=x)"


def test_comma_and_semicolon_do_not_end_values_outside_kv_lists():
    assert redact_secrets("DB_PASS=foo,bar") == "DB_PASS=***"
    assert redact_secrets("password=abc def; echo hi") == "password=***"


def test_connection_string_pairs_end_at_semicolon():
    assert redact_secrets("Server=x;Password=p@ss;Database=y") == "Server=x;Password=***;Database=y"
    assert redact_secrets("Data Source=h;User Id=u;Pwd=a b c;Encrypt=true") == "Data Source=h;User Id=u;Pwd=***;Encrypt=true"


def test_pass_keyword_has_a_left_boundary():
    assert redact_secrets("compass = north") == "compass = north"
    assert redact_secrets("bypass: true value") == "bypass: true value"
    for text in ("DB_PASS=x1y2", "PGPASS=x1y2", "db-pass: x1y2", "pass=x1y2"):
        assert "x1y2" not in redact_secrets(text), text


@pytest.mark.parametrize(
    "text,secret",
    [
        ('DB_PASSWORD = os.getenv("DB_PASSWORD", "prodpass9")', "prodpass9"),
        ('password = config.get("pw") or "zz9secret"', "zz9secret"),
        ('password=os.environ.get("X","hunter3")', "hunter3"),
        ('"password": os.environ.get("X") or "prodpass9"', "prodpass9"),
        ('password: str = "realsecret"', "realsecret"),
        ('password: Optional[str] = "realsecret"', "realsecret"),
        ('password: str = Field(default="prodpass9")', "prodpass9"),
        ('password = decrypt("abcdefgh")', "abcdefgh"),
    ],
)
def test_literals_inside_code_values_are_masked(text, secret):
    out = redact_secrets(text)
    assert secret not in out and "***" in out


@pytest.mark.parametrize(
    "text",
    [
        'DB_PASSWORD = os.getenv("DB_PASSWORD")',
        'password = os.environ["DB_PASSWORD"]',
        'password: str = ""',
        "password: str = None",
        'password: str = os.getenv("X")',
        "password = getpass.getpass()",
        "password = settings.DB_PASSWORD",
    ],
)
def test_code_references_are_not_mangled(text):
    assert redact_secrets(text) == text


def test_env_var_name_argument_is_kept_but_default_masked():
    assert redact_secrets('DB_PASSWORD = os.getenv("DB_PASSWORD", "prodpass9")') == 'DB_PASSWORD = os.getenv("DB_PASSWORD", "***")'


@pytest.mark.parametrize(
    "text,secret",
    [
        ('signing_key = "abcdef123456"', "abcdef123456"),
        ("SIGNING_KEY=abcdef1234", "abcdef1234"),
        ("client_key: abcdefghijk", "abcdefghijk"),
        ('signingKey = "abcdefghij"', "abcdefghij"),
        ("<password>hunter2</password>", "hunter2"),
        ("<secret>abcd1234</secret>", "abcd1234"),
        ("<apiKey>abcd1234xyz</apiKey>", "abcd1234xyz"),
        ('<db-password attr="x">p4ssw0rd</db-password>', "p4ssw0rd"),
        ("mysql -u root -phunter2 mydb", "hunter2"),
        ('mysqldump -u r -p"my pass" db', "my pass"),
        ("mysqldump --password hunter2 db", "hunter2"),
        ("tool --db-password=hunter2", "hunter2"),
        ("tool --api-key 'abcdef123456'", "abcdef123456"),
        ("redis-cli -h x -a sekret123 ping", "sekret123"),
    ],
)
def test_additional_secret_forms_are_masked(text, secret):
    assert secret not in redact_secrets(text)


@pytest.mark.parametrize(
    "text",
    [
        "primary_key=True",
        'foreign_key="users.id"',
        'ForeignKey("users.id")',
        'cache_key = "user_profile_page"',
        "sort_key = 'created_at_desc'",
        "key = 'short'",
        "mysql -h db -P3306 mydb",
        "psql -p 5432 -h db",
        "--password-file /run/secrets/pw",
        "monkey = 'abcdefghijkl'",
    ],
)
def test_non_secret_forms_are_not_mangled(text):
    assert redact_secrets(text) == text
