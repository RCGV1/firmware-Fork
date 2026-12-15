#include "KissLink.h"

#if HAS_KISS_RADIO
#include "Throttle.h"
#include "UptimeClock.h"
#include <arpa/inet.h>
#include <cerrno>
#include <fcntl.h>
#include <netinet/tcp.h>
#include <poll.h>
#include <sys/socket.h>
#include <unistd.h>

namespace
{
class TcpLink final : public KissLink
{
  public:
    TcpLink(const sockaddr_storage &address, socklen_t length) : address(address), length(length) {}
    ~TcpLink() override { close(); }
    bool open() override
    {
        if (ready)
            return true;
        if (fd < 0) {
            fd = ::socket(address.ss_family, SOCK_STREAM, 0);
            if (fd < 0)
                return false;
            if (::fcntl(fd, F_SETFD, FD_CLOEXEC) < 0 || ::fcntl(fd, F_SETFL, O_NONBLOCK) < 0) {
                close();
                return false;
            }
            int one = 1;
            ::setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &one, sizeof(one));
            ::setsockopt(fd, SOL_SOCKET, SO_KEEPALIVE, &one, sizeof(one));
#ifdef SO_NOSIGPIPE
            ::setsockopt(fd, SOL_SOCKET, SO_NOSIGPIPE, &one, sizeof(one));
#endif
            startedMs = Time::getMillis();
            if (::connect(fd, reinterpret_cast<const sockaddr *>(&address), length) == 0)
                return ready = true;
            if (errno != EINPROGRESS) {
                close();
                return false;
            }
        }
        pollfd state = {fd, POLLOUT, 0};
        if (::poll(&state, 1, 0) > 0) {
            int error = 0;
            socklen_t size = sizeof(error);
            if (::getsockopt(fd, SOL_SOCKET, SO_ERROR, &error, &size) == 0 && !error)
                return ready = true;
            close();
        } else if (Throttle::hasElapsed(startedMs, 2000)) {
            close();
        }
        return false;
    }
    bool connecting() const override { return fd >= 0 && !ready; }
    bool isOpen() const override { return ready; }
    void close() override
    {
        if (fd >= 0)
            ::close(fd);
        fd = -1;
        ready = false;
    }
    int read(uint8_t *data, size_t capacity) override
    {
        const ssize_t count = ::recv(fd, data, capacity, 0);
        if (count > 0)
            return static_cast<int>(count);
        return count < 0 && transient() ? 0 : -1;
    }
    int write(const uint8_t *data, size_t length) override
    {
#ifdef MSG_NOSIGNAL
        const ssize_t count = ::send(fd, data, length, MSG_NOSIGNAL);
#else
        const ssize_t count = ::send(fd, data, length, 0);
#endif
        if (count > 0)
            return static_cast<int>(count);
        return count < 0 && transient() ? 0 : -1;
    }

  private:
    static bool transient() { return errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR; }
    sockaddr_storage address;
    socklen_t length;
    int fd = -1;
    bool ready = false;
    uint32_t startedMs = 0;
};
} // namespace

std::unique_ptr<KissLink> makeKissTcpLink(const std::string &text, int port)
{
    if (port < 1 || port > 65535)
        return nullptr;
    sockaddr_storage storage = {};
    auto *v4 = reinterpret_cast<sockaddr_in *>(&storage);
    auto *v6 = reinterpret_cast<sockaddr_in6 *>(&storage);
    socklen_t length;
    if (::inet_pton(AF_INET, text.c_str(), &v4->sin_addr) == 1) {
        v4->sin_family = AF_INET;
        v4->sin_port = htons(static_cast<uint16_t>(port));
        length = sizeof(*v4);
    } else if (::inet_pton(AF_INET6, text.c_str(), &v6->sin6_addr) == 1) {
        v6->sin6_family = AF_INET6;
        v6->sin6_port = htons(static_cast<uint16_t>(port));
        length = sizeof(*v6);
    } else {
        return nullptr;
    }
    return std::make_unique<TcpLink>(storage, length);
}
#endif
