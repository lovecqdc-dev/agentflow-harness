package com.agentflow.api;

import org.junit.jupiter.api.Test;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.test.context.ActiveProfiles;

@SpringBootTest
// API context tests use the same isolated datasource and JWT config as authentication integration tests.
@ActiveProfiles("test")
class AgentFlowApiApplicationTests {
    @Test
    void contextLoads() {}
}
