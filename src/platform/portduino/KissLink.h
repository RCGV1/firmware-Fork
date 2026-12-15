#pragma once

#include "configuration.h"

#if defined(ARCH_PORTDUINO) && !defined(ARCH_PORTDUINO_WASM) && !defined(_WIN32)
#define HAS_KISS_RADIO 1
#else
#define HAS_KISS_RADIO 0
#endif

#if HAS_KISS_RADIO
#include <cstddef>
#include <cstdint>
#include <memory>
#include <string>

class KissLink
{
  public:
    virtual ~KissLink() = default;
    virtual bool open() = 0;
    virtual bool connecting() const = 0;
    virtual bool isOpen() const = 0;
    virtual void close() = 0;
    // Nonblocking: zero means would-block, -1 means disconnected.
    virtual int read(uint8_t *data, size_t capacity) = 0;
    virtual int write(const uint8_t *data, size_t length) = 0;
};

// Numeric IPv4/IPv6 only: startup and reconnect never block on DNS.
std::unique_ptr<KissLink> makeKissTcpLink(const std::string &address, int port);
#endif
