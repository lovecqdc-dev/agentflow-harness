package com.agentflow.api.context;

import java.util.List;

public record CurrentUser(String userId, String username, String tenantId, List<String> roles) {
}
