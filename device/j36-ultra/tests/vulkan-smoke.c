/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
/* Run on the packaged ARM runtime with DISPLAY set to the app's X server. */
#define VK_USE_PLATFORM_XLIB_KHR
#include <vulkan/vulkan.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define VK(call) do { VkResult r=(call); if (r!=VK_SUCCESS) { fprintf(stderr,"%s returned %d\n",#call,r); return 1; } } while(0)

int main(void)
{
    Display *d=XOpenDisplay(NULL);
    if (!d) return 1;
    Window window=XCreateSimpleWindow(d,DefaultRootWindow(d),0,0,160,120,0,0,0);
    XMapWindow(d,window);
    XSync(d,False);
    const char *extensions[]={VK_KHR_SURFACE_EXTENSION_NAME,VK_KHR_XLIB_SURFACE_EXTENSION_NAME};
    VkApplicationInfo app={.sType=VK_STRUCTURE_TYPE_APPLICATION_INFO,.pApplicationName="J36 Vulkan test",.apiVersion=VK_API_VERSION_1_1};
    VkInstanceCreateInfo ci={.sType=VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO,.pApplicationInfo=&app,.enabledExtensionCount=2,.ppEnabledExtensionNames=extensions};
    VkInstance vk;
    VK(vkCreateInstance(&ci,NULL,&vk));
    VkXlibSurfaceCreateInfoKHR sci={.sType=VK_STRUCTURE_TYPE_XLIB_SURFACE_CREATE_INFO_KHR,.dpy=d,.window=window};
    VkSurfaceKHR surface;
    VK(vkCreateXlibSurfaceKHR(vk,&sci,NULL,&surface));
    uint32_t count=1;
    VkPhysicalDevice gpu;
    VK(vkEnumeratePhysicalDevices(vk,&count,&gpu));
    if (!count) return 1;
    VkPhysicalDeviceProperties props;
    vkGetPhysicalDeviceProperties(gpu,&props);
    printf("Vulkan %u.%u.%u on %s\n",VK_API_VERSION_MAJOR(props.apiVersion),VK_API_VERSION_MINOR(props.apiVersion),VK_API_VERSION_PATCH(props.apiVersion),props.deviceName);
    float priority=1;
    VkBool32 present=0;
    VK(vkGetPhysicalDeviceSurfaceSupportKHR(gpu,0,surface,&present));
    if (!present) return 1;
    VkDeviceQueueCreateInfo qi={.sType=VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO,.queueCount=1,.pQueuePriorities=&priority};
    const char *swap=VK_KHR_SWAPCHAIN_EXTENSION_NAME;
    VkDeviceCreateInfo di={.sType=VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO,.queueCreateInfoCount=1,.pQueueCreateInfos=&qi,.enabledExtensionCount=1,.ppEnabledExtensionNames=&swap};
    VkDevice device;
    VK(vkCreateDevice(gpu,&di,NULL,&device));
    VkQueue queue;
    vkGetDeviceQueue(device,0,0,&queue);
    VkSurfaceCapabilitiesKHR caps;
    VK(vkGetPhysicalDeviceSurfaceCapabilitiesKHR(gpu,surface,&caps));
    uint32_t n=0;
    VK(vkGetPhysicalDeviceSurfaceFormatsKHR(gpu,surface,&n,NULL));
    VkSurfaceFormatKHR *formats=calloc(n,sizeof *formats);
    VK(vkGetPhysicalDeviceSurfaceFormatsKHR(gpu,surface,&n,formats));
    VkSurfaceFormatKHR format={0};
    for (unsigned i=0;i<n;i++) if (formats[i].format==VK_FORMAT_B8G8R8A8_UNORM || formats[i].format==VK_FORMAT_R8G8B8A8_UNORM) { format=formats[i]; break; }
    free(formats);
    if (!format.format) return 1;
    VkSwapchainCreateInfoKHR si={.sType=VK_STRUCTURE_TYPE_SWAPCHAIN_CREATE_INFO_KHR,.surface=surface,.minImageCount=caps.minImageCount,
        .imageFormat=format.format,.imageColorSpace=format.colorSpace,.imageExtent=caps.currentExtent,.imageArrayLayers=1,
        .imageUsage=VK_IMAGE_USAGE_TRANSFER_DST_BIT|VK_IMAGE_USAGE_TRANSFER_SRC_BIT,.imageSharingMode=VK_SHARING_MODE_EXCLUSIVE,
        .preTransform=caps.currentTransform,.compositeAlpha=caps.supportedCompositeAlpha & -caps.supportedCompositeAlpha,.presentMode=VK_PRESENT_MODE_FIFO_KHR,.clipped=VK_TRUE};
    VkSwapchainKHR chain;
    VK(vkCreateSwapchainKHR(device,&si,NULL,&chain));
    VK(vkGetSwapchainImagesKHR(device,chain,&n,NULL));
    VkImage *images=calloc(n,sizeof *images);
    VK(vkGetSwapchainImagesKHR(device,chain,&n,images));
    VkBufferCreateInfo bi={.sType=VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO,.size=4,.usage=VK_BUFFER_USAGE_TRANSFER_DST_BIT,.sharingMode=VK_SHARING_MODE_EXCLUSIVE};
    VkBuffer buffer;
    VK(vkCreateBuffer(device,&bi,NULL,&buffer));
    VkMemoryRequirements req; VkPhysicalDeviceMemoryProperties types;
    vkGetBufferMemoryRequirements(device,buffer,&req);vkGetPhysicalDeviceMemoryProperties(gpu,&types);
    uint32_t type=0;
    VkMemoryPropertyFlags flags=VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT|VK_MEMORY_PROPERTY_HOST_COHERENT_BIT;
    while (type<types.memoryTypeCount && (!(req.memoryTypeBits & (1u<<type)) || (types.memoryTypes[type].propertyFlags&flags)!=flags)) type++;
    if (type==types.memoryTypeCount) return 1;
    VkMemoryAllocateInfo alloc={.sType=VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO,.allocationSize=req.size,.memoryTypeIndex=type};
    VkDeviceMemory memory;
    VK(vkAllocateMemory(device,&alloc,NULL,&memory));VK(vkBindBufferMemory(device,buffer,memory,0));
    VkCommandPoolCreateInfo pi={.sType=VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO,.queueFamilyIndex=0,.flags=VK_COMMAND_POOL_CREATE_RESET_COMMAND_BUFFER_BIT};
    VkCommandPool pool; VK(vkCreateCommandPool(device,&pi,NULL,&pool));
    VkCommandBufferAllocateInfo ai={.sType=VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO,.commandPool=pool,.level=VK_COMMAND_BUFFER_LEVEL_PRIMARY,.commandBufferCount=1};
    VkCommandBuffer cb;VK(vkAllocateCommandBuffers(device,&ai,&cb));
    VkFenceCreateInfo fi={.sType=VK_STRUCTURE_TYPE_FENCE_CREATE_INFO};
    VkFence ready;VK(vkCreateFence(device,&fi,NULL,&ready));
    for (unsigned frame=0;frame<2;frame++) {
        uint32_t i;
        VK(vkAcquireNextImageKHR(device,chain,UINT64_MAX,VK_NULL_HANDLE,ready,&i));
        VK(vkWaitForFences(device,1,&ready,VK_TRUE,UINT64_MAX));VK(vkResetFences(device,1,&ready));
        VkCommandBufferBeginInfo begin={.sType=VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO};
        VK(vkBeginCommandBuffer(cb,&begin));
        VkImageMemoryBarrier b={.sType=VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER,.dstAccessMask=VK_ACCESS_TRANSFER_WRITE_BIT,
            .oldLayout=VK_IMAGE_LAYOUT_UNDEFINED,.newLayout=VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL,
            .srcQueueFamilyIndex=VK_QUEUE_FAMILY_IGNORED,.dstQueueFamilyIndex=VK_QUEUE_FAMILY_IGNORED,.image=images[i],
            .subresourceRange={VK_IMAGE_ASPECT_COLOR_BIT,0,1,0,1}};
        vkCmdPipelineBarrier(cb,VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT,VK_PIPELINE_STAGE_TRANSFER_BIT,0,0,NULL,0,NULL,1,&b);
        VkClearColorValue color={.float32={1-frame,frame,1-frame,1}};
        vkCmdClearColorImage(cb,images[i],b.newLayout,&color,1,&b.subresourceRange);
        b.srcAccessMask=VK_ACCESS_TRANSFER_WRITE_BIT;b.dstAccessMask=VK_ACCESS_TRANSFER_READ_BIT;b.oldLayout=b.newLayout;b.newLayout=VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL;
        vkCmdPipelineBarrier(cb,VK_PIPELINE_STAGE_TRANSFER_BIT,VK_PIPELINE_STAGE_TRANSFER_BIT,0,0,NULL,0,NULL,1,&b);
        VkBufferImageCopy region={.imageSubresource={VK_IMAGE_ASPECT_COLOR_BIT,0,0,1},.imageExtent={1,1,1}};
        vkCmdCopyImageToBuffer(cb,images[i],b.newLayout,buffer,1,&region);
        VkMemoryBarrier readback={.sType=VK_STRUCTURE_TYPE_MEMORY_BARRIER,.srcAccessMask=VK_ACCESS_TRANSFER_WRITE_BIT,.dstAccessMask=VK_ACCESS_HOST_READ_BIT};
        b.srcAccessMask=VK_ACCESS_TRANSFER_READ_BIT;b.dstAccessMask=0;b.oldLayout=b.newLayout;b.newLayout=VK_IMAGE_LAYOUT_PRESENT_SRC_KHR;
        vkCmdPipelineBarrier(cb,VK_PIPELINE_STAGE_TRANSFER_BIT,VK_PIPELINE_STAGE_HOST_BIT|VK_PIPELINE_STAGE_BOTTOM_OF_PIPE_BIT,0,1,&readback,0,NULL,1,&b);
        VK(vkEndCommandBuffer(cb));
        VkSubmitInfo submit={.sType=VK_STRUCTURE_TYPE_SUBMIT_INFO,.commandBufferCount=1,.pCommandBuffers=&cb};
        VK(vkQueueSubmit(queue,1,&submit,VK_NULL_HANDLE));VK(vkQueueWaitIdle(queue));
        void *pixel;VK(vkMapMemory(device,memory,0,4,0,&pixel));
        const unsigned char expected[4]={255*(1-frame),255*frame,255*(1-frame),255};
        if (memcmp(pixel,expected,4)) return 1;
        vkUnmapMemory(device,memory);
        VkPresentInfoKHR show={.sType=VK_STRUCTURE_TYPE_PRESENT_INFO_KHR,.swapchainCount=1,.pSwapchains=&chain,.pImageIndices=&i};
        VK(vkQueuePresentKHR(queue,&show));VK(vkQueueWaitIdle(queue));VK(vkResetCommandBuffer(cb,0));
    }
    printf("Two X11 swapchain images cleared, read back and presented\n");
    free(images);vkDestroyFence(device,ready,NULL);vkDestroyCommandPool(device,pool,NULL);
    vkDestroyBuffer(device,buffer,NULL);vkFreeMemory(device,memory,NULL);vkDestroySwapchainKHR(device,chain,NULL);
    vkDestroyDevice(device,NULL);vkDestroySurfaceKHR(vk,surface,NULL);vkDestroyInstance(vk,NULL);XCloseDisplay(d);
    return 0;
}
