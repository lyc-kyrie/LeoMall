package com.leomall.core.web;

import java.util.concurrent.BlockingQueue;
import java.util.concurrent.RejectedExecutionHandler;
import java.util.concurrent.ThreadFactory;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;

/**
 * 阶段2E-O3：提交任务时自动复制 MDC 的线程池。
 *
 * JDK 的 ThreadPoolExecutor 没有 Spring ThreadPoolTaskExecutor 的 TaskDecorator，
 * 但本项目的导购池刻意用 JDK 原生实现（要显式 AbortPolicy），
 * 所以这里用子类在 execute 入口统一包装，业务代码零改动。
 */
public class MdcThreadPoolExecutor extends ThreadPoolExecutor {

    public MdcThreadPoolExecutor(int corePoolSize, int maximumPoolSize, long keepAliveTime,
                                 TimeUnit unit, BlockingQueue<Runnable> workQueue,
                                 ThreadFactory threadFactory, RejectedExecutionHandler handler) {
        super(corePoolSize, maximumPoolSize, keepAliveTime, unit, workQueue, threadFactory, handler);
    }

    @Override
    public void execute(Runnable command) {
        super.execute(MdcRunnable.wrap(command));
    }
}
