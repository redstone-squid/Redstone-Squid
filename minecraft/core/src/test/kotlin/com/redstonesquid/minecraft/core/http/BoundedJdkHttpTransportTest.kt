package com.redstonesquid.minecraft.core.http

import com.sun.net.httpserver.HttpServer
import java.net.InetSocketAddress
import java.net.URI
import java.time.Duration
import java.util.concurrent.CountDownLatch
import java.util.concurrent.ExecutionException
import java.util.concurrent.TimeUnit
import org.junit.jupiter.api.AfterEach
import org.junit.jupiter.api.Test
import kotlin.test.assertContentEquals
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class BoundedJdkHttpTransportTest {
    private var server: HttpServer? = null

    @AfterEach
    fun stopServer() {
        server?.stop(0)
    }

    @Test
    fun `transport rejects plaintext remote endpoints`() {
        assertFailsWith<IllegalArgumentException> {
            BoundedJdkHttpTransport(URI("http://example.com/v1/"))
        }
    }

    @Test
    fun `transport sends bounded JSON without following redirects`() {
        val local = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0).also { server = it }
        var receivedAuthorization: String? = null
        local.createContext("/v1/ok") { exchange ->
            receivedAuthorization = exchange.requestHeaders.getFirst("Authorization")
            exchange.responseHeaders.add("Content-Type", "application/json")
            exchange.responseHeaders.add("Cache-Control", "private, no-store")
            val body = "{\"ok\":true}".encodeToByteArray()
            exchange.sendResponseHeaders(200, body.size.toLong())
            exchange.responseBody.use { it.write(body) }
        }
        local.createContext("/v1/redirect") { exchange ->
            exchange.responseHeaders.add("Location", "/v1/ok")
            exchange.sendResponseHeaders(302, -1)
            exchange.close()
        }
        local.start()
        val transport = localTransport(local)
        val secret = "Bearer sqpt_secret-never-print"
        val request = BackendRequest(
            method = BackendHttpMethod.POST,
            pathAndQuery = "/ok",
            body = "{}",
            headers = mapOf("Authorization" to secret),
            maxResponseBytes = 1024,
            requireNoStoreResponse = true,
        )

        val response = transport.execute(request).join()
        val redirect = transport.execute(
            BackendRequest(BackendHttpMethod.GET, "/redirect", maxResponseBytes = 1024),
        ).join()

        assertEquals(200, response.statusCode)
        assertEquals(secret, receivedAuthorization)
        assertEquals(302, redirect.statusCode)
        assertFalse(secret in request.toString())
    }

    @Test
    fun `transport sends schematic PUT as unchanged binary bytes`() {
        val local = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0).also { server = it }
        var receivedBytes: ByteArray? = null
        var receivedContentType: String? = null
        var receivedMethod: String? = null
        local.createContext("/v1/schematic") { exchange ->
            receivedMethod = exchange.requestMethod
            receivedContentType = exchange.requestHeaders.getFirst("Content-Type")
            receivedBytes = exchange.requestBody.use { it.readAllBytes() }
            exchange.sendResponseHeaders(202, -1)
            exchange.close()
        }
        local.start()

        val bytes = byteArrayOf(0x1f, 0x8b.toByte(), 0, -1)
        val response = localTransport(local).execute(
            BackendRequest(BackendHttpMethod.PUT, "/schematic", maxResponseBytes = 1024, binaryBody = bytes),
        ).join()

        assertEquals(202, response.statusCode)
        assertEquals("PUT", receivedMethod)
        assertEquals("application/octet-stream", receivedContentType)
        assertContentEquals(bytes, receivedBytes)
    }

    @Test
    fun `transport enforces response budget and no-store response policy`() {
        val local = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0).also { server = it }
        local.createContext("/v1/large") { exchange ->
            val body = "x".repeat(64).encodeToByteArray()
            exchange.sendResponseHeaders(200, body.size.toLong())
            exchange.responseBody.use { it.write(body) }
        }
        local.createContext("/v1/cacheable") { exchange ->
            val body = "{}".encodeToByteArray()
            exchange.sendResponseHeaders(200, body.size.toLong())
            exchange.responseBody.use { it.write(body) }
        }
        local.start()
        val transport = localTransport(local)

        val tooLarge = assertFailsWith<java.util.concurrent.CompletionException> {
            transport.execute(
                BackendRequest(BackendHttpMethod.GET, "/large", maxResponseBytes = 16),
            ).join()
        }
        val cacheable = assertFailsWith<java.util.concurrent.CompletionException> {
            transport.execute(
                BackendRequest(
                    BackendHttpMethod.GET,
                    "/cacheable",
                    maxResponseBytes = 16,
                    requireNoStoreResponse = true,
                ),
            ).join()
        }

        assertTrue(tooLarge.cause is BackendResponseTooLargeException)
        assertTrue(cacheable.cause is BackendProtocolException)
    }

    @Test
    fun `transport timeout also bounds a response body that stalls after headers`() {
        val local = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0).also { server = it }
        val headersSent = CountDownLatch(1)
        val releaseBody = CountDownLatch(1)
        local.createContext("/v1/stalled") { exchange ->
            exchange.sendResponseHeaders(200, 0)
            exchange.responseBody.use { body ->
                body.write('x'.code)
                body.flush()
                headersSent.countDown()
                releaseBody.await()
            }
        }
        local.start()
        val transport = BoundedJdkHttpTransport(
            apiBaseUri = URI("http://127.0.0.1:${local.address.port}/v1/"),
            connectTimeout = Duration.ofSeconds(2),
            requestTimeout = Duration.ofMillis(300),
            allowInsecureLoopback = true,
        )

        try {
            val response = transport.execute(
                BackendRequest(BackendHttpMethod.GET, "/stalled", maxResponseBytes = 16),
            )
            val failure = assertFailsWith<ExecutionException> { response.get(2, TimeUnit.SECONDS) }

            assertEquals(0L, headersSent.count, "server did not start the response body")
            assertTrue(failure.cause is BackendTransportException)
            assertEquals("Backend request timed out", failure.cause?.message)
        } finally {
            releaseBody.countDown()
        }
    }

    private fun localTransport(local: HttpServer): BoundedJdkHttpTransport = BoundedJdkHttpTransport(
        apiBaseUri = URI("http://127.0.0.1:${local.address.port}/v1/"),
        connectTimeout = Duration.ofSeconds(2),
        requestTimeout = Duration.ofSeconds(2),
        allowInsecureLoopback = true,
    )
}
