<template>
  <div class="page">
    <aside class="sidebar">
      <div class="brand">AgentFlow</div>
      <div class="nav-item active">首页</div>
      <div class="nav-item">Agent 配置</div>
      <div class="nav-item">工具注册</div>
      <div class="nav-item">任务运行</div>
      <div class="nav-item">Trace 追踪</div>
      <div class="nav-item">评测报告</div>
    </aside>
    <main class="main">
      <section class="hero">
        <div>
          <p class="eyebrow">Enterprise Agent Harness</p>
          <h1>工具调用型 Agent 执行评测与可靠性治理平台</h1>
          <p class="desc">支持 Agent 配置、Tool Contract、AgentState、Trace、Eval、Human Review 和私有化部署。</p>
        </div>
        <el-button type="primary">创建 Agent</el-button>
      </section>
      <section class="cards">
        <el-card><template #header>API 服务</template><p>Spring Boot 业务后端</p><code>/api/health</code></el-card>
        <el-card><template #header>Runtime 服务</template><p>FastAPI Agent Runtime</p><code>/health</code></el-card>
        <el-card><template #header>部署方式</template><p>Docker Compose 私有化部署</p><code>deploy/docker-compose.yml</code></el-card>
      </section>
    </main>
  </div>
</template>
