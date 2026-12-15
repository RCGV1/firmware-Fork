#pragma once
#include <string>

struct KissRadioConfig {
    std::string address = "127.0.0.1";
    std::string source;
    std::string destination = "MESH";
    int tcpPort = 0;
    int port = 0;
    int bitrate = 1200;
    int txDelayMs = 300;
    int txTailMs = 100;

    bool valid() const;
};
