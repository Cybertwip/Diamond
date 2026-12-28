// SPDX-License-Identifier: GPL-3.0-only
package org.chromium.support_lib_glue;

import android.webkit.WebMessage;
import java.lang.reflect.InvocationHandler;
import java.lang.reflect.Proxy;
import java.util.ArrayList;
import java.util.Arrays;
import junit.framework.TestCase;

public class WebMessageAdapterTest extends TestCase {
	// Exercise the same indirect calls that an application's copy of the
	// AndroidX boundary interface makes, without packaging a copy of AndroidX.
	public interface Message {
		String getData();
		InvocationHandler[] getPorts();
		String[] getSupportedFeatures();
	}

	public void testStringMessageWithoutTransfers() {
		String text = "hello\n\u2603";
		WebMessage original = new WebMessage(text);
		InvocationHandler delegate = SupportLibReflectionUtil.createInvocationHandlerFor(
				new SupportLibReflectionUtil.WebMessageAdapter(original.getData()));
		Message message = (Message) Proxy.newProxyInstance(getClass().getClassLoader(),
				new Class<?>[] { Message.class }, delegate);
		assertEquals(original.getData(), message.getData());
		assertNull(original.getPorts());
		assertNull(message.getPorts());
		assertFalse(Arrays.asList(message.getSupportedFeatures()).contains("WEB_MESSAGE_ARRAY_BUFFER"));
		assertTrue(Arrays.asList(new SupportLibReflectionUtil.WebViewProviderFactory()
				.getSupportedFeatures()).contains("WEB_MESSAGE_LISTENER"));
	}

	public void testReplyProxyRetainsPeer() {
		ArrayList<String> replies = new ArrayList<>();
		SupportLibReflectionUtil.JsReplyProxyAdapter proxy =
				new SupportLibReflectionUtil.JsReplyProxyAdapter(replies::add);
		Object peer = proxy.getOrCreatePeer(Object::new);
		assertNotNull(peer);
		assertSame(peer, proxy.getOrCreatePeer(() -> { throw new AssertionError(); }));
		proxy.postMessage("one");
		proxy.postMessage("two");
		assertEquals(Arrays.asList("one", "two"), replies);
	}
}
