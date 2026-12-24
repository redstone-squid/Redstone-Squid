//! Blocking HTTP requests to one trusted API origin, with redirects and proxies disabled.
//!
//! API adapters build relative `/v1/` requests and supply the session bearer when needed.
//! `ApiClient` sends each request once, bounds the response, and decodes either JSON data or
//! backend problem details. The command layer coordinates retries and session renewal.

use std::collections::BTreeMap;
use std::fs;
use std::io::{self, Read};
use std::path::Path;
use std::time::Duration;

use reqwest::StatusCode;
use reqwest::blocking::{Client, Response};
use reqwest::header::{
    ACCEPT, ACCEPT_LANGUAGE, AUTHORIZATION, CONTENT_TYPE, HeaderMap, HeaderValue, RETRY_AFTER,
    USER_AGENT,
};
use reqwest::redirect::Policy;
use reqwest::tls::Version;
use serde::de::DeserializeOwned;
use serde::{Deserialize, Serialize};
use serde_json::Value;
use thiserror::Error;
use uuid::Uuid;
use zeroize::Zeroizing;

use crate::credential::SecretBytes;
use crate::form::RendererCapabilities;
use crate::locale::Locale;
use crate::origin::ApiOrigin;
use crate::profile::{Profile, ProfileError};
use crate::version::VersionInfo;

const MAXIMUM_CA_BYTES: u64 = 1024 * 1024;
const MAXIMUM_REQUEST_BYTES: usize = 8 * 1024 * 1024;
const MAXIMUM_RESPONSE_BYTES: u64 = 8 * 1024 * 1024;
const MAXIMUM_QUERY_PARAMETERS: usize = 32;
const MAXIMUM_QUERY_VALUE_BYTES: usize = 1024;
const DEFAULT_CONNECT_TIMEOUT: Duration = Duration::from_secs(10);
const DEFAULT_REQUEST_TIMEOUT: Duration = Duration::from_secs(60);
/// Slowest upload to wait for (1 Mbit/s); each upload's timeout grows with its file size.
const MINIMUM_UPLOAD_BYTES_PER_SECOND: u64 = 125_000;
const PROTOCOL_HEADER: &str = "squid-protocol";
const CAPABILITIES_HEADER: &str = "squid-renderer-capabilities";
const INSTANCE_HEADER: &str = "squid-client-instance";
const REQUEST_ID_HEADER: &str = "request-id";
const IDEMPOTENCY_HEADER: &str = "idempotency-key";

/// Supported request methods; retry behavior can classify these without parsing strings.
#[derive(Clone, Copy, Debug, Eq, PartialEq, serde::Deserialize, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum ApiMethod {
    Get,
    Post,
    Put,
    Patch,
    Delete,
}

impl ApiMethod {
    const fn as_reqwest(self) -> reqwest::Method {
        match self {
            Self::Get => reqwest::Method::GET,
            Self::Post => reqwest::Method::POST,
            Self::Put => reqwest::Method::PUT,
            Self::Patch => reqwest::Method::PATCH,
            Self::Delete => reqwest::Method::DELETE,
        }
    }

    /// Whether the method is idempotent by HTTP semantics (GET, PUT, or DELETE).
    ///
    /// This classification does not send or retry a request.
    #[must_use]
    pub const fn is_idempotent(self) -> bool {
        matches!(self, Self::Get | Self::Put | Self::Delete)
    }
}

/// A validated UUID identifying one CLI installation.
#[derive(Clone, Copy, Debug, Eq, PartialEq, serde::Deserialize, Serialize)]
#[serde(transparent)]
pub struct ClientInstanceId(Uuid);

impl ClientInstanceId {
    /// Generate a new opaque installation identifier.
    #[must_use]
    pub fn generate() -> Self {
        Self(Uuid::new_v4())
    }

    /// Validate a persisted installation identifier.
    pub fn parse(value: &str) -> Result<Self, TransportError> {
        Uuid::parse_str(value)
            .map(Self)
            .map_err(|_error| TransportError::InvalidInstanceId)
    }

    /// Hyphenated lowercase value used in request headers.
    #[must_use]
    pub fn as_string(self) -> String {
        self.0.hyphenated().to_string()
    }
}

/// A request to be checked against the client's origin before sending.
///
/// Construction does not validate the path. `validate` and the send methods require a `/v1/`
/// path without traversal, query text, or a fragment; add query values with `with_query_param`.
pub struct ApiRequest {
    method: ApiMethod,
    path: String,
    query: Vec<(String, String)>,
    body: Option<ApiRequestBody>,
    idempotency_key: Option<Uuid>,
    if_match: Option<String>,
}

enum ApiRequestBody {
    Json(Vec<u8>),
    File {
        file: fs::File,
        length: u64,
        content_type: String,
    },
}

impl ApiRequest {
    /// Construct a body-free request.
    #[must_use]
    pub fn new(method: ApiMethod, path: impl Into<String>) -> Self {
        Self {
            method,
            path: path.into(),
            query: Vec::new(),
            body: None,
            idempotency_key: None,
            if_match: None,
        }
    }

    /// Add one bounded query parameter which will be percent-encoded by the URL serializer.
    pub fn with_query_param(
        mut self,
        name: impl Into<String>,
        value: impl Into<String>,
    ) -> Result<Self, TransportError> {
        let name = name.into();
        let value = value.into();
        let valid_name = !name.is_empty()
            && name
                .bytes()
                .all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'_' | b'-'));
        if !valid_name
            || value.len() > MAXIMUM_QUERY_VALUE_BYTES
            || value.chars().any(char::is_control)
            || self.query.len() >= MAXIMUM_QUERY_PARAMETERS
        {
            return Err(TransportError::InvalidQueryParameter);
        }
        self.query.push((name, value));
        Ok(self)
    }

    /// Replace the body with serialized JSON, rejecting it if it exceeds eight MiB.
    pub fn with_json(mut self, value: &impl Serialize) -> Result<Self, TransportError> {
        let body = serde_json::to_vec(value).map_err(TransportError::SerializeJson)?;
        if body.len() > MAXIMUM_REQUEST_BYTES {
            return Err(TransportError::RequestTooLarge);
        }
        self.body = Some(ApiRequestBody::Json(body));
        Ok(self)
    }

    /// Replace the body with an open, nonempty regular file for an image or video upload.
    ///
    /// Reject symlinks and files larger than `maximum_bytes`. Sending streams the file with
    /// its recorded length; the caller must keep its contents unchanged until sending ends.
    pub fn with_file(
        mut self,
        path: &Path,
        content_type: &str,
        maximum_bytes: u64,
    ) -> Result<Self, TransportError> {
        if maximum_bytes == 0 || !is_request_media_type(content_type) {
            return Err(TransportError::InvalidUploadContentType);
        }
        let metadata = fs::symlink_metadata(path).map_err(TransportError::Io)?;
        if metadata.file_type().is_symlink() || !metadata.is_file() {
            return Err(TransportError::InvalidUploadFile);
        }
        if metadata.len() == 0 {
            return Err(TransportError::EmptyUploadFile);
        }
        if metadata.len() > maximum_bytes {
            return Err(TransportError::UploadFileTooLarge);
        }
        let file = fs::File::open(path).map_err(TransportError::Io)?;
        let opened_metadata = file.metadata().map_err(TransportError::Io)?;
        if !opened_metadata.is_file() || opened_metadata.len() != metadata.len() {
            return Err(TransportError::InvalidUploadFile);
        }
        self.body = Some(ApiRequestBody::File {
            file,
            length: metadata.len(),
            content_type: String::from(content_type),
        });
        Ok(self)
    }

    /// Require the strong revision validator that the user read before editing.
    #[must_use]
    pub fn with_if_match(mut self, value: impl Into<String>) -> Self {
        self.if_match = Some(value.into());
        self
    }

    /// Attach an idempotency key generated or persisted by the recovery layer.
    #[must_use]
    pub const fn with_idempotency_key(mut self, value: Uuid) -> Self {
        self.idempotency_key = Some(value);
        self
    }

    /// Validate the same-origin routing and body limits before persistence or sending.
    pub fn validate(&self) -> Result<(), TransportError> {
        validate_endpoint_path(&self.path)?;
        if self.body.as_ref().is_some_and(
            |body| matches!(body, ApiRequestBody::Json(bytes) if bytes.len() > MAXIMUM_REQUEST_BYTES),
        ) {
            return Err(TransportError::RequestTooLarge);
        }
        Ok(())
    }
}

impl std::fmt::Debug for ApiRequest {
    fn fmt(&self, formatter: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        formatter
            .debug_struct("ApiRequest")
            .field("method", &self.method)
            .field("path", &self.path)
            .field("query", &format_args!("[{} parameters]", self.query.len()))
            .field("body", &self.body.as_ref().map(ApiRequestBody::redacted))
            .field("idempotency_key", &self.idempotency_key)
            .finish()
    }
}

impl ApiRequestBody {
    fn redacted(&self) -> String {
        match self {
            Self::Json(body) => format!("[{} JSON bytes]", body.len()),
            Self::File { length, .. } => format!("[{length} file bytes]"),
        }
    }
}

/// Successful response metadata plus the decoded JSON body.
#[derive(Debug)]
pub struct ApiResponse<T> {
    pub status: u16,
    pub data: T,
    pub request_id: Option<String>,
}

/// Backend error details normalized from either supported problem-response format.
///
/// `code` and `context` let callers handle application conditions without parsing the localized
/// message. `decode_problem` accepts the legacy error envelope and RFC problem details.
#[derive(Clone, Debug, Deserialize, Eq, PartialEq)]
pub struct ApiProblem {
    pub code: String,
    pub message: String,
    #[serde(default)]
    pub field_errors: BTreeMap<String, String>,
    #[serde(default)]
    pub retryable: bool,
    #[serde(default)]
    pub suggested_action: Option<String>,
    #[serde(default)]
    pub context: BTreeMap<String, Value>,
}

impl ApiProblem {
    /// Return a narrower application error code carried in the RFC problem context.
    #[must_use]
    pub fn application_code(&self, key: &str) -> Option<&str> {
        self.context.get(key).and_then(Value::as_str)
    }
}

#[derive(Debug, Deserialize)]
struct LegacyProblemEnvelope {
    error: ApiProblem,
    #[serde(default)]
    request_id: Option<String>,
}

#[derive(Debug, Deserialize)]
struct RfcProblemDetail {
    title: String,
    #[serde(default)]
    detail: Option<String>,
    #[serde(default)]
    code: Option<String>,
    #[serde(default)]
    context: Option<BTreeMap<String, Value>>,
}

impl RfcProblemDetail {
    fn into_problem(self) -> ApiProblem {
        let context = self.context.unwrap_or_default();
        let retryable = context
            .get("retryable")
            .and_then(Value::as_bool)
            .unwrap_or(false);
        let suggested_action = context
            .get("suggested_action")
            .and_then(Value::as_str)
            .map(String::from);
        ApiProblem {
            code: self.code.unwrap_or_else(|| String::from("HTTP_ERROR")),
            message: self.detail.unwrap_or(self.title),
            field_errors: BTreeMap::new(),
            retryable,
            suggested_action,
            context,
        }
    }
}

/// A blocking client tied to one origin, protocol, locale, and installation ID.
///
/// Redirects are disabled to keep credentials on the selected origin. Environment proxies are
/// also disabled. Requests have a ten-second connection timeout and a sixty-second total timeout,
/// which uploads extend by the time their file takes at one Mbit/s.
/// This layer does not retry failed API operations; callers decide whether recovery is safe.
#[derive(Clone, Debug)]
pub struct ApiClient {
    origin: ApiOrigin,
    client: Client,
    default_headers: HeaderMap,
}

impl ApiClient {
    /// Build a redirect-free client only from an explicitly trusted, validated profile.
    pub fn for_profile(
        profile: &Profile,
        locale: Locale,
        instance: ClientInstanceId,
        renderer_capabilities: &RendererCapabilities,
    ) -> Result<Self, TransportError> {
        profile.validate().map_err(TransportError::InvalidProfile)?;
        Self::new(
            profile.origin.clone(),
            locale,
            instance,
            renderer_capabilities,
            profile.ca_certificate.as_deref(),
        )
    }

    fn new(
        origin: ApiOrigin,
        locale: Locale,
        instance: ClientInstanceId,
        renderer_capabilities: &RendererCapabilities,
        custom_ca: Option<&Path>,
    ) -> Result<Self, TransportError> {
        let version = VersionInfo::current();
        let mut default_headers = HeaderMap::new();
        default_headers.insert(ACCEPT, HeaderValue::from_static("application/json"));
        default_headers.insert(
            ACCEPT_LANGUAGE,
            HeaderValue::from_str(locale.code()).map_err(|_error| TransportError::InvalidHeader)?,
        );
        default_headers.insert(
            USER_AGENT,
            HeaderValue::from_str(&format!("squid/{}", version.cli_version))
                .map_err(|_error| TransportError::InvalidHeader)?,
        );
        default_headers.insert(
            PROTOCOL_HEADER,
            HeaderValue::from_str(&version.maximum_protocol.to_string())
                .map_err(|_error| TransportError::InvalidHeader)?,
        );
        default_headers.insert(
            CAPABILITIES_HEADER,
            HeaderValue::from_str(&renderer_capabilities.header_value())
                .map_err(|_error| TransportError::InvalidHeader)?,
        );
        default_headers.insert(
            INSTANCE_HEADER,
            HeaderValue::from_str(&instance.as_string())
                .map_err(|_error| TransportError::InvalidHeader)?,
        );

        let mut builder = Client::builder()
            .default_headers(default_headers.clone())
            .redirect(Policy::none())
            .no_proxy()
            .connect_timeout(DEFAULT_CONNECT_TIMEOUT)
            .timeout(DEFAULT_REQUEST_TIMEOUT)
            .min_tls_version(Version::TLS_1_2);
        if origin.scheme() == "https" {
            builder = builder.https_only(true);
        }
        if let Some(path) = custom_ca {
            builder = builder.add_root_certificate(read_ca_certificate(path)?);
        }
        let client = builder.build().map_err(TransportError::BuildClient)?;
        Ok(Self {
            origin,
            client,
            default_headers,
        })
    }

    /// Send once and decode a successful JSON response of at most eight MiB.
    ///
    /// Nonempty responses must declare JSON or problem+JSON. Non-success statuses return an
    /// HTTP error with parsed problem details when available, including redirect statuses.
    pub fn send_json<T: DeserializeOwned>(
        &self,
        request: ApiRequest,
        bearer_token: Option<&SecretBytes>,
    ) -> Result<ApiResponse<T>, TransportError> {
        let response = self.send(request, bearer_token)?;
        self.decode_json_response(response)
    }

    /// Send a request whose successful response must not contain a body.
    pub fn send_no_content(
        &self,
        request: ApiRequest,
        bearer_token: Option<&SecretBytes>,
    ) -> Result<ApiResponse<()>, TransportError> {
        let response = self.send(request, bearer_token)?;
        let decoded = self.decode_raw_response(response)?;
        if !decoded.body.is_empty() {
            return Err(TransportError::UnexpectedResponseBody);
        }
        Ok(ApiResponse {
            status: decoded.status,
            data: (),
            request_id: decoded.request_id,
        })
    }

    fn send(
        &self,
        request: ApiRequest,
        bearer_token: Option<&SecretBytes>,
    ) -> Result<Response, TransportError> {
        request.validate()?;
        let mut url = format!("{}{}", self.origin.as_str(), request.path);
        if !request.query.is_empty() {
            let query = request
                .query
                .iter()
                .fold(
                    url::form_urlencoded::Serializer::new(String::new()),
                    |mut query, (name, value)| {
                        query.append_pair(name, value);
                        query
                    },
                )
                .finish();
            url.push('?');
            url.push_str(&query);
        }
        let mut builder = self.client.request(request.method.as_reqwest(), url);
        if let Some(body) = request.body {
            builder = match body {
                ApiRequestBody::Json(body) => builder
                    .header(CONTENT_TYPE, HeaderValue::from_static("application/json"))
                    .body(body),
                ApiRequestBody::File {
                    file,
                    length,
                    content_type,
                } => builder
                    .header(
                        CONTENT_TYPE,
                        HeaderValue::from_str(&content_type)
                            .map_err(|_error| TransportError::InvalidUploadContentType)?,
                    )
                    .timeout(
                        DEFAULT_REQUEST_TIMEOUT
                            + Duration::from_secs(length / MINIMUM_UPLOAD_BYTES_PER_SECOND),
                    )
                    .body(reqwest::blocking::Body::sized(file, length)),
            };
        }
        if let Some(version) = request.if_match {
            builder = builder.header(reqwest::header::IF_MATCH, version);
        }
        if let Some(key) = request.idempotency_key {
            builder = builder.header(IDEMPOTENCY_HEADER, key.hyphenated().to_string());
        }
        if let Some(token) = bearer_token {
            let mut combined = Zeroizing::new(b"Bearer ".to_vec());
            combined.extend_from_slice(token.expose());
            let mut combined = HeaderValue::from_bytes(&combined)
                .map_err(|_error| TransportError::InvalidBearerToken)?;
            combined.set_sensitive(true);
            builder = builder.header(AUTHORIZATION, combined);
        }
        builder.send().map_err(TransportError::Request)
    }

    /// Headers fixed at construction, exposed only for contract tests and diagnostics.
    #[must_use]
    pub const fn default_headers(&self) -> &HeaderMap {
        &self.default_headers
    }

    fn decode_json_response<T: DeserializeOwned>(
        &self,
        response: Response,
    ) -> Result<ApiResponse<T>, TransportError> {
        let decoded = self.decode_raw_response(response)?;
        let data = serde_json::from_slice(&decoded.body).map_err(TransportError::InvalidJson)?;
        Ok(ApiResponse {
            status: decoded.status,
            data,
            request_id: decoded.request_id,
        })
    }

    fn decode_raw_response(&self, response: Response) -> Result<RawApiResponse, TransportError> {
        if response.url().scheme() != self.origin.scheme()
            || response.url().host_str() != origin_host(&self.origin)
            || response.url().port_or_known_default() != Some(self.origin.port())
        {
            return Err(TransportError::CrossOriginResponse);
        }
        let status = response.status();
        let request_id = response
            .headers()
            .get(REQUEST_ID_HEADER)
            .and_then(|value| value.to_str().ok())
            .map(String::from);
        let retry_after = response
            .headers()
            .get(RETRY_AFTER)
            .and_then(|value| value.to_str().ok())
            .map(String::from);
        let content_type = response
            .headers()
            .get(CONTENT_TYPE)
            .and_then(|value| value.to_str().ok())
            .map(String::from);
        let body = read_bounded(response)?;
        if !body.is_empty() && !content_type.as_deref().is_some_and(is_json_content_type) {
            return Err(TransportError::InvalidContentType);
        }
        if !status.is_success() {
            let (problem, problem_request_id) = decode_problem(&body);
            return Err(TransportError::Http {
                status: status.as_u16(),
                problem,
                request_id: problem_request_id.or(request_id),
                retry_after,
            });
        }
        Ok(RawApiResponse {
            status: status.as_u16(),
            request_id,
            body,
        })
    }
}

struct RawApiResponse {
    status: u16,
    request_id: Option<String>,
    body: Vec<u8>,
}

fn decode_problem(body: &[u8]) -> (Option<ApiProblem>, Option<String>) {
    if let Ok(envelope) = serde_json::from_slice::<LegacyProblemEnvelope>(body) {
        return (Some(envelope.error), envelope.request_id);
    }
    match serde_json::from_slice::<RfcProblemDetail>(body) {
        Ok(problem) => (Some(problem.into_problem()), None),
        Err(_error) => (None, None),
    }
}

fn origin_host(origin: &ApiOrigin) -> Option<&str> {
    origin
        .as_str()
        .split_once("://")
        .map(|(_scheme, authority)| authority)
        .and_then(|authority| authority.rsplit_once(':').map(|(host, _port)| host))
        .map(|host| host.trim_matches(['[', ']']))
}

fn validate_endpoint_path(path: &str) -> Result<(), TransportError> {
    if !path.starts_with("/v1/")
        || path.contains("//")
        || path.contains('\\')
        || path.contains('?')
        || path.contains('#')
        || path
            .split('/')
            .any(|segment| segment == "." || segment == "..")
        || !path
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'/' | b'-' | b'_' | b'.'))
    {
        return Err(TransportError::InvalidEndpointPath);
    }
    Ok(())
}

fn is_json_content_type(value: &str) -> bool {
    let essence = value
        .split_once(';')
        .map_or(value, |(essence, _parameters)| essence)
        .trim();
    essence.eq_ignore_ascii_case("application/json")
        || essence.eq_ignore_ascii_case("application/problem+json")
}

fn is_request_media_type(value: &str) -> bool {
    let Some((top_level, subtype)) = value.split_once('/') else {
        return false;
    };
    matches!(top_level, "image" | "video")
        && !subtype.is_empty()
        && !subtype.contains('/')
        && value.bytes().all(|byte| {
            byte.is_ascii_alphanumeric()
                || matches!(
                    byte,
                    b'!' | b'#'
                        | b'$'
                        | b'%'
                        | b'&'
                        | b'\''
                        | b'*'
                        | b'+'
                        | b'-'
                        | b'.'
                        | b'/'
                        | b'^'
                        | b'_'
                        | b'`'
                        | b'|'
                        | b'~'
                )
        })
}

fn read_ca_certificate(path: &Path) -> Result<reqwest::Certificate, TransportError> {
    let metadata = fs::symlink_metadata(path).map_err(TransportError::Io)?;
    if metadata.file_type().is_symlink() || !metadata.is_file() {
        return Err(TransportError::InvalidCaCertificate);
    }
    if metadata.len() > MAXIMUM_CA_BYTES {
        return Err(TransportError::CaCertificateTooLarge);
    }
    let file = fs::File::open(path).map_err(TransportError::Io)?;
    let mut bytes = Vec::new();
    file.take(MAXIMUM_CA_BYTES + 1)
        .read_to_end(&mut bytes)
        .map_err(TransportError::Io)?;
    if bytes.len() as u64 > MAXIMUM_CA_BYTES {
        return Err(TransportError::CaCertificateTooLarge);
    }
    reqwest::Certificate::from_pem(&bytes).map_err(TransportError::ParseCaCertificate)
}

fn read_bounded(response: Response) -> Result<Vec<u8>, TransportError> {
    if response
        .content_length()
        .is_some_and(|length| length > MAXIMUM_RESPONSE_BYTES)
    {
        return Err(TransportError::ResponseTooLarge);
    }
    let mut body = Vec::new();
    response
        .take(MAXIMUM_RESPONSE_BYTES + 1)
        .read_to_end(&mut body)
        .map_err(TransportError::Io)?;
    if body.len() as u64 > MAXIMUM_RESPONSE_BYTES {
        return Err(TransportError::ResponseTooLarge);
    }
    Ok(body)
}

/// Request construction, TLS, network, bounded-response, or backend HTTP failure.
#[derive(Debug, Error)]
pub enum TransportError {
    #[error("client instance ID must be a UUID")]
    InvalidInstanceId,
    #[error("API profile is not trusted or valid: {0}")]
    InvalidProfile(#[source] ProfileError),
    #[error("endpoint must be a normalized /v1/ path without a query or fragment")]
    InvalidEndpointPath,
    #[error("query parameter name, value, or count is invalid")]
    InvalidQueryParameter,
    #[error("request header value is invalid")]
    InvalidHeader,
    #[error("bearer token cannot be represented safely in an HTTP header")]
    InvalidBearerToken,
    #[error("JSON request exceeded eight MiB")]
    RequestTooLarge,
    #[error("upload path must be a regular non-symlink file that does not change while opening")]
    InvalidUploadFile,
    #[error("upload file must not be empty")]
    EmptyUploadFile,
    #[error("upload file exceeds the server-advertised source-byte limit")]
    UploadFileTooLarge,
    #[error("upload content type must be a valid image/* or video/* media type")]
    InvalidUploadContentType,
    #[error("custom CA certificate must be a regular non-symlink file")]
    InvalidCaCertificate,
    #[error("custom CA certificate exceeds one MiB")]
    CaCertificateTooLarge,
    #[error("custom CA certificate could not be parsed: {0}")]
    ParseCaCertificate(#[source] reqwest::Error),
    #[error("HTTP client could not be configured: {0}")]
    BuildClient(#[source] reqwest::Error),
    #[error("HTTP request failed: {0}")]
    Request(#[source] reqwest::Error),
    #[error("HTTP response came from a different origin")]
    CrossOriginResponse,
    #[error("HTTP response exceeded eight MiB")]
    ResponseTooLarge,
    #[error("non-empty HTTP response did not use a JSON content type")]
    InvalidContentType,
    #[error("HTTP response was not valid JSON: {0}")]
    InvalidJson(#[source] serde_json::Error),
    #[error("HTTP response unexpectedly contained a body")]
    UnexpectedResponseBody,
    #[error("JSON request could not be serialized: {0}")]
    SerializeJson(#[source] serde_json::Error),
    #[error("backend returned HTTP {status}")]
    Http {
        status: u16,
        problem: Option<ApiProblem>,
        request_id: Option<String>,
        retry_after: Option<String>,
    },
    #[error("local transport input or output failed: {0}")]
    Io(#[source] io::Error),
}

impl TransportError {
    /// Whether the backend refused the supplied authentication credentials.
    #[must_use]
    pub fn is_unauthorized(&self) -> bool {
        matches!(self, Self::Http { status: 401, .. })
    }

    /// Whether sending the request failed, rather than receiving an HTTP rejection.
    #[must_use]
    pub fn is_network_failure(&self) -> bool {
        matches!(self, Self::Request(_))
    }
}

/// Map an HTTP status to the CLI's stable error class without interpreting localized text.
#[must_use]
pub const fn status_class(status: StatusCode) -> crate::exit::ExitStatus {
    status_code_class(status.as_u16())
}

/// Map a raw HTTP status to the CLI's stable error class.
#[must_use]
pub const fn status_code_class(status: u16) -> crate::exit::ExitStatus {
    match status {
        401 => crate::exit::ExitStatus::Authentication,
        403 => crate::exit::ExitStatus::Authorization,
        409 => crate::exit::ExitStatus::Conflict,
        429 => crate::exit::ExitStatus::RateLimited,
        500..=599 => crate::exit::ExitStatus::Unavailable,
        _ => crate::exit::ExitStatus::ServerRejection,
    }
}

#[cfg(test)]
mod tests {
    use std::error::Error;
    use std::io;
    use std::io::{Read, Write};
    use std::net::{TcpListener, TcpStream};
    use std::thread;

    use serde::Deserialize;
    use serde_json::Value;

    use super::{
        ApiClient, ApiMethod, ApiRequest, ClientInstanceId, TransportError, status_class,
        status_code_class, validate_endpoint_path,
    };
    use crate::exit::ExitStatus;
    use crate::form::RendererCapabilities;
    use crate::locale::Locale;
    use crate::origin::ApiOrigin;
    use crate::profile::Profile;

    #[derive(Debug, Deserialize, Eq, PartialEq)]
    struct ResponseBody {
        ok: bool,
    }

    fn read_http_request(stream: &mut TcpStream) -> io::Result<Vec<u8>> {
        let mut request = Vec::new();
        let mut expected_length = None;
        loop {
            let mut chunk = [0_u8; 1024];
            let length = stream.read(&mut chunk)?;
            if length == 0 {
                break;
            }
            request.extend_from_slice(&chunk[..length]);
            if expected_length.is_none() {
                if let Some(header_end) =
                    request.windows(4).position(|window| window == b"\r\n\r\n")
                {
                    let headers = String::from_utf8_lossy(&request[..header_end]);
                    let content_length = headers.lines().find_map(|line| {
                        line.split_once(':').and_then(|(name, value)| {
                            name.eq_ignore_ascii_case("content-length")
                                .then(|| value.trim().parse::<usize>().ok())
                                .flatten()
                        })
                    });
                    expected_length = content_length.map(|length| header_end + 4 + length);
                }
            }
            if expected_length.is_some_and(|length| request.len() >= length) {
                break;
            }
        }
        Ok(request)
    }

    #[test]
    fn rejects_paths_that_could_change_origin_or_routing() {
        assert!(validate_endpoint_path("/v1/drafts").is_ok());
        for invalid in [
            "https://evil.example/v1/drafts",
            "/v1/../admin",
            "/v1/drafts?token=x",
            "/v1//drafts",
            "/api/v1/drafts",
        ] {
            assert!(
                validate_endpoint_path(invalid).is_err(),
                "accepted {invalid}"
            );
        }
    }

    #[test]
    fn refuses_untrusted_profiles_and_redacts_request_bodies() -> Result<(), Box<dyn Error>> {
        let mut profile = Profile::new(ApiOrigin::parse("https://example.com")?);
        profile.trusted = false;
        assert!(matches!(
            ApiClient::for_profile(
                &profile,
                Locale::En,
                ClientInstanceId::generate(),
                &RendererCapabilities::prompt(false),
            ),
            Err(TransportError::InvalidProfile(_)),
        ));
        let request = ApiRequest::new(ApiMethod::Post, "/v1/drafts")
            .with_json(&serde_json::json!({"private": "do-not-print"}))?;
        let debug = format!("{request:?}");
        assert!(!debug.contains("do-not-print"));
        assert!(debug.contains("[26 JSON bytes]"));
        Ok(())
    }

    #[test]
    fn streams_a_bounded_file_with_fixed_framing() -> Result<(), Box<dyn Error>> {
        let listener = TcpListener::bind("127.0.0.1:0")?;
        let address = listener.local_addr()?;
        let server = thread::spawn(move || -> io::Result<Vec<u8>> {
            let (mut stream, _peer) = listener.accept()?;
            let request = read_http_request(&mut stream)?;
            stream.write_all(
                b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 11\r\nConnection: close\r\n\r\n{\"ok\":true}",
            )?;
            Ok(request)
        });
        let mut source = tempfile::NamedTempFile::new()?;
        source.write_all(b"pixels")?;
        source.flush()?;
        let profile = Profile::new(ApiOrigin::parse(&format!("http://{address}"))?);
        let client = ApiClient::for_profile(
            &profile,
            Locale::En,
            ClientInstanceId::generate(),
            &RendererCapabilities::prompt(false),
        )?;
        let response = client.send_json::<ResponseBody>(
            ApiRequest::new(ApiMethod::Post, "/v1/submissions/media").with_file(
                source.path(),
                "image/png",
                32,
            )?,
            None,
        )?;
        assert_eq!(response.data, ResponseBody { ok: true });
        let request = server
            .join()
            .map_err(|_error| io::Error::other("test server panicked"))??;
        let request_text = String::from_utf8_lossy(&request);
        let lowercase = request_text.to_ascii_lowercase();
        assert!(lowercase.contains("content-type: image/png"));
        assert!(lowercase.contains("content-length: 6"));
        assert!(request.ends_with(b"pixels"));
        Ok(())
    }

    #[test]
    fn maps_http_statuses_to_stable_exit_classes() {
        assert_eq!(
            status_class(reqwest::StatusCode::UNAUTHORIZED),
            ExitStatus::Authentication
        );
        assert_eq!(
            status_class(reqwest::StatusCode::FORBIDDEN),
            ExitStatus::Authorization
        );
        assert_eq!(
            status_class(reqwest::StatusCode::CONFLICT),
            ExitStatus::Conflict
        );
        assert_eq!(
            status_class(reqwest::StatusCode::TOO_MANY_REQUESTS),
            ExitStatus::RateLimited
        );
        assert_eq!(
            status_class(reqwest::StatusCode::SERVICE_UNAVAILABLE),
            ExitStatus::Unavailable,
        );
        assert_eq!(status_code_class(422), ExitStatus::ServerRejection);
    }

    #[test]
    fn sends_required_headers_and_decodes_json() -> Result<(), Box<dyn Error>> {
        let listener = TcpListener::bind("127.0.0.1:0")?;
        let address = listener.local_addr()?;
        let server = thread::spawn(move || -> io::Result<String> {
            let (mut stream, _peer) = listener.accept()?;
            let mut request = vec![0_u8; 4096];
            let length = stream.read(&mut request)?;
            let request = String::from_utf8_lossy(&request[..length]).into_owned();
            stream.write_all(
                b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nRequest-Id: req-7\r\nContent-Length: 11\r\nConnection: close\r\n\r\n{\"ok\":true}",
            )?;
            Ok(request)
        });
        let origin = ApiOrigin::parse(&format!("http://{address}"))?;
        let profile = Profile::new(origin);
        let client = ApiClient::for_profile(
            &profile,
            Locale::En,
            ClientInstanceId::generate(),
            &RendererCapabilities::prompt(false),
        )?;
        let response = client.send_json::<ResponseBody>(
            ApiRequest::new(ApiMethod::Get, "/v1/capabilities")
                .with_query_param("category", "door & gate")?
                .with_if_match("\"runtime-settings-1-r7\""),
            None,
        )?;
        assert_eq!(response.data, ResponseBody { ok: true });
        assert_eq!(response.request_id.as_deref(), Some("req-7"));
        let request = server
            .join()
            .map_err(|_error| io::Error::other("test server panicked"))??;
        let lowercase = request.to_ascii_lowercase();
        assert!(lowercase.starts_with("get /v1/capabilities?category=door+%26+gate http/1.1"));
        assert!(lowercase.contains("squid-protocol:"));
        assert!(lowercase.contains("squid-renderer-capabilities:"));
        assert!(lowercase.contains("cli.control.text.v1"));
        assert!(!lowercase.contains("cli.handoff.v1"));
        assert!(lowercase.contains("squid-client-instance:"));
        assert!(lowercase.contains("accept-language: en"));
        assert!(lowercase.contains("if-match: \"runtime-settings-1-r7\""));
        Ok(())
    }

    #[test]
    fn decodes_rfc_problem_details_and_preserves_application_context() -> Result<(), Box<dyn Error>>
    {
        let listener = TcpListener::bind("127.0.0.1:0")?;
        let address = listener.local_addr()?;
        let server = thread::spawn(move || -> io::Result<()> {
            let (mut stream, _peer) = listener.accept()?;
            let mut request = [0_u8; 1024];
            let _length = stream.read(&mut request)?;
            let body = br#"{"title":"Conflict","status":409,"detail":"Awaiting approval.","code":"CONFLICT","context":{"cli_auth_code":"cli_authorization_pending","retryable":true}}"#;
            let headers = format!(
                "HTTP/1.1 409 Conflict\r\nContent-Type: application/problem+json\r\nRequest-Id: req-problem\r\nContent-Length: {}\r\nConnection: close\r\n\r\n",
                body.len(),
            );
            stream.write_all(headers.as_bytes())?;
            stream.write_all(body)
        });
        let origin = ApiOrigin::parse(&format!("http://{address}"))?;
        let profile = Profile::new(origin);
        let client = ApiClient::for_profile(
            &profile,
            Locale::En,
            ClientInstanceId::generate(),
            &RendererCapabilities::prompt(false),
        )?;
        let result = client.send_json::<Value>(
            ApiRequest::new(ApiMethod::Post, "/v1/cli/auth/enrollments/exchange"),
            None,
        );
        match result {
            Err(TransportError::Http {
                status,
                problem: Some(problem),
                request_id,
                ..
            }) => {
                assert_eq!(status, 409);
                assert_eq!(problem.code, "CONFLICT");
                assert_eq!(problem.message, "Awaiting approval.");
                assert!(problem.retryable);
                assert_eq!(
                    problem.application_code("cli_auth_code"),
                    Some("cli_authorization_pending"),
                );
                assert_eq!(request_id.as_deref(), Some("req-problem"));
            }
            other => return Err(format!("unexpected transport result: {other:?}").into()),
        }
        server
            .join()
            .map_err(|_error| io::Error::other("test server panicked"))??;
        Ok(())
    }

    #[test]
    fn does_not_follow_redirects() -> Result<(), Box<dyn Error>> {
        let listener = TcpListener::bind("127.0.0.1:0")?;
        let address = listener.local_addr()?;
        let server = thread::spawn(move || -> io::Result<()> {
            let (mut stream, _peer) = listener.accept()?;
            let mut request = [0_u8; 1024];
            let _length = stream.read(&mut request)?;
            stream.write_all(
                b"HTTP/1.1 302 Found\r\nLocation: https://evil.example/\r\nContent-Length: 0\r\nConnection: close\r\n\r\n",
            )
        });
        let origin = ApiOrigin::parse(&format!("http://{address}"))?;
        let profile = Profile::new(origin);
        let client = ApiClient::for_profile(
            &profile,
            Locale::En,
            ClientInstanceId::generate(),
            &RendererCapabilities::prompt(false),
        )?;
        let result =
            client.send_json::<Value>(ApiRequest::new(ApiMethod::Get, "/v1/capabilities"), None);
        assert!(matches!(
            result,
            Err(TransportError::Http { status: 302, .. })
        ));
        server
            .join()
            .map_err(|_error| io::Error::other("test server panicked"))??;
        Ok(())
    }
}
