package com.agentflow.api.auth.dto;

public record LoginResponse(String token, UserResponse user) {
}
