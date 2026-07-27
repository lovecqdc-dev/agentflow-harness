package com.agentflow.api.run.dto;

import java.util.List;

/**
 * 返回一个 Run 明细资源的稳定分页结构，供 Steps、Tool Calls、AgentState 和 Trace 共同复用。
 *
 * @param items 当前页数据，只包含对应资源允许对管理端公开的字段
 * @param page 从 0 开始的页号
 * @param size 调用方请求的页大小
 * @param total 当前租户当前 Run 下该资源的总记录数
 * @param <T> 明细资源响应类型
 */
public record RunDetailPageResponse<T>(List<T> items, int page, int size, long total) {
}
